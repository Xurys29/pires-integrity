"""Cadastra lote sintético persistente e exporta resultados reais dos serviços de ME."""
import csv
from datetime import date, datetime, time
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import struct
import uuid
import zlib

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from sistema_pires import models as m
from sistema_pires.services.calcs.registro_medicoes import (
    calculate_series, register_reading, register_reading_review,
)

VERSION = 'cadastrar-lote-me/1.0'
NAMESPACE = uuid.UUID('84338ae6-bc75-4af4-9670-9eab463d32e7')


def demo_png(value=''):
    """Imagem de teste visivelmente marcada FICTICIO; usa somente biblioteca padrão."""
    glyphs = {
        'F':['11111','10000','10000','11110','10000','10000','10000'],
        'I':['111','010','010','010','010','010','111'],
        'C':['01111','10000','10000','10000','10000','10000','01111'],
        'T':['11111','00100','00100','00100','00100','00100','00100'],
        'O':['01110','10001','10001','10001','10001','10001','01110'],
        'M':['10001','11011','10101','10101','10001','10001','10001'],
        '.':['0','0','0','0','0','1','1'],
        '0':['01110','10001','10011','10101','11001','10001','01110'],
        '1':['010','110','010','010','010','010','111'],
        '2':['01110','10001','00001','00010','00100','01000','11111'],
        '3':['11110','00001','00001','01110','00001','00001','11110'],
        '4':['00010','00110','01010','10010','11111','00010','00010'],
        '5':['11111','10000','10000','11110','00001','00001','11110'],
        '6':['01110','10000','10000','11110','10001','10001','01110'],
        '7':['11111','00001','00010','00100','01000','01000','01000'],
        '8':['01110','10001','10001','01110','10001','10001','01110'],
        '9':['01110','10001','10001','01111','00001','00001','01110'],
        ' ':['000']*7,
    }
    width,height=600,200
    pixels=bytearray([242,247,249])*(width*height)
    def text(label,y,scale,color):
        x=25
        for char in label:
            bitmap=glyphs.get(char,glyphs[' '])
            for yy,row in enumerate(bitmap):
                for xx,bit in enumerate(row):
                    if bit=='1':
                        for sy in range(scale):
                            for sx in range(scale):
                                px,py=x+xx*scale+sx,y+yy*scale+sy
                                if px<width and py<height:
                                    offset=(py*width+px)*3;pixels[offset:offset+3]=bytes(color)
            x+=(len(bitmap[0])+1)*scale
    text('FICTICIO',25,8,(9,62,86))
    if value:text(value+' MM',115,6,(9,62,86))
    def chunk(kind,data):
        return struct.pack('!I',len(data))+kind+data+struct.pack('!I',zlib.crc32(kind+data)&0xffffffff)
    raw=b''.join(b'\x00'+bytes(pixels[y*width*3:(y+1)*width*3]) for y in range(height))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!2I5B',width,height,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(raw))+chunk(b'IEND',b'')


def demo_pdf():
    """PDF mínimo válido, marcado como documento fictício sem valor técnico."""
    stream=b'BT /F1 16 Tf 50 750 Td (FICTICIO - LOTE DE DEMONSTRACAO - SEM VALOR TECNICO) Tj ET'
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
    result=bytearray(b'%PDF-1.4\n'); offsets=[0]
    for i,body in enumerate(objects,1):
        offsets.append(len(result));result.extend(f'{i} 0 obj\n'.encode()+body+b'\nendobj\n')
    xref=len(result);result.extend(f'xref\n0 {len(objects)+1}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:result.extend(f'{offset:010d} 00000 n \n'.encode())
    result.extend(f'trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    return bytes(result)


class Command(BaseCommand):
    help = 'Cadastra lote JSON sintético, salva no banco e exporta a conferência dos cálculos reais.'

    def add_arguments(self, parser):
        parser.add_argument('--arquivo',default=str(Path(settings.BASE_DIR)/'output/lote_me_sintetico/lote_me.json'))
        parser.add_argument('--usuario',required=True,help='Login de um superusuário existente e ativo.')
        parser.add_argument('--saida',default=str(Path(settings.BASE_DIR)/'output/conferencia_me'))

    def handle(self, *args, **options):
        """Orquestrador: validar entrada, cadastrar uma vez, comparar e exportar."""
        self.created_files=[]
        path=Path(options['arquivo'])
        try:
            content=path.read_bytes();self.lote=json.loads(content)
            self.check_input()
            self.actor=get_user_model()._default_manager.get_by_natural_key(options['usuario'])
            if not self.actor.is_active or not self.actor.is_superuser:
                raise CommandError('O importador demonstrativo exige superusuário ativo.')
        except CommandError:raise
        except (OSError,ValueError,KeyError,TypeError,get_user_model().DoesNotExist) as exc:
            raise CommandError('Não foi possível ler o lote/usuário: '+str(exc)) from exc
        self.digest=hashlib.sha256(content).hexdigest()
        try:
            with transaction.atomic():
                result,reused=self.register_once()
        except Exception as exc:
            # Banco reverte; remove apenas os arquivos que este comando acabou de criar.
            for storage,name in self.created_files:
                try:storage.delete(name)
                except OSError:pass
            if isinstance(exc,CommandError):raise
            raise CommandError('Cadastro revertido: '+str(exc)) from exc
        # Exportação fora da transação: se falhar, repetir reexporta o recibo salvo.
        try:
            output=self.export(result,Path(options['saida']))
        except OSError as exc:
            raise CommandError('Os dados foram salvos. A exportação falhou; repita o mesmo comando: '+str(exc)) from exc
        self.stdout.write(self.style.SUCCESS('Lote '+('já existente; conferência reexportada' if reused else 'cadastrado e salvo')+'.'))
        self.stdout.write('Empresa: '+result['company_name'])
        self.stdout.write('Admin: '+result['company_admin'])
        self.stdout.write('Conferência: '+str(output))
        self.stdout.write('Aceite técnico: PENDENTE DA ENGENHARIA. Registros e anexos são FICTÍCIOS.')
        if any(row['divergencias'] for row in result['resultados']):
            raise CommandError('Lote salvo, mas há divergências: consulte a conferência exportada.')

    def check_input(self):
        """Passo 1: aceita somente lote explicitamente sintético e completo."""
        lote=self.lote
        if lote.get('origem')!='SINTETICA' or not lote.get('identificacao') or not lote.get('casos'):
            raise CommandError('Use o lote SINTETICA gerado pelo script de demonstração.')
        if len(lote['identificacao'])>150:raise CommandError('Identificação do lote muito longa.')
        seen=set()
        for case in lote['casos']:
            if case.get('ficticio') is not True:raise CommandError('Todos os casos precisam ser fictícios.')
            if case['id'] in seen:raise CommandError('IDs de cenário duplicados.')
            seen.add(case['id'])
            ids=[r['id'] for r in case['leituras']]
            if not ids or len(ids)!=len(set(ids)):raise CommandError('Leituras ausentes ou IDs duplicados.')
            for row in case['leituras']:
                date.fromisoformat(row['data'])
                if row['unidade']!='mm' or row['decisao_simulada'] not in ('valid','invalid'):
                    raise CommandError('Unidade/decisão não suportada neste lote demonstrativo.')
            if any(not state.get('esperado') for state in case['estados']):
                raise CommandError('O lote precisa dos resultados esperados independentes.')

    def make(self, model, **data):
        """Apoio: cria e audita um registro sem contornar as validações do model."""
        obj=model.objects.create(created_by=self.actor,updated_by=self.actor,**data)
        m.AuditEvent.objects.create(company=self.company,entity_type=obj._meta.label_lower,
            entity_id=obj.pk,action='demo.me.create',actor=self.actor,occurred_at=timezone.now(),
            after={'ficticio':True,'lote':self.lote['identificacao']},created_by=self.actor,updated_by=self.actor)
        return obj

    def file(self,name,content,mime,purpose):
        """Apoio: grava anexo fictício no storage configurado e calcula seus metadados."""
        obj=m.StoredFile(company=self.company,original_name=name,mime_type=mime,
            size_bytes=len(content),sha256=hashlib.sha256(content).hexdigest(),purpose=purpose,
            verified_at=timezone.now(),source={'sintetico':True,'lote':self.lote['identificacao']},
            created_by=self.actor,updated_by=self.actor)
        obj.file.save(name,ContentFile(content),save=False)
        self.created_files.append((obj.file.storage,obj.file.name));obj.save()
        return obj

    def register_once(self):
        """Passo 2: isola o lote em empresa própria e impede duplicação/sobrescrita."""
        key=self.lote['identificacao']
        self.company,_=m.Company.objects.get_or_create(pk=uuid.uuid5(NAMESPACE,key),defaults={
            'name':'[SINTETICO ME] '+key,'legal_name':'DEMONSTRACAO - SEM USO OPERACIONAL',
            'created_by':self.actor,'updated_by':self.actor})
        self.company=m.Company.objects.select_for_update().get(pk=self.company.pk)
        request=uuid.uuid5(NAMESPACE,'import:'+key)
        receipt=m.OperationReceipt.objects.filter(company=self.company,action='demo.me.import',request_id=request).first()
        if receipt:
            if receipt.digest!=self.digest:raise CommandError('Este lote já foi importado com outro conteúdo. Use nova identificação; não sobrescreva o histórico.')
            return receipt.result,True
        results=[]
        for case in self.lote['casos']:
            results.extend(self.register_case(case))
        result={'versao_importador':VERSION,'lote':key,'sha256_entrada':self.digest,
            'criado_em':timezone.now().isoformat(),'actor_id':str(self.actor.pk),
            'company_id':str(self.company.pk),'company_name':self.company.name,
            'company_admin':reverse('admin:sistema_pires_company_change',args=[self.company.pk]),
            'ficticio':True,'aceite_engenharia':'PENDENTE','resultados':results}
        self.make(m.OperationReceipt,company=self.company,request_id=request,actor=self.actor,
            action='demo.me.import',digest=self.digest,result=result)
        return result,False

    def moment(self, text, hour=9):
        """Apoio: preserva a data civil usando o fuso do Django."""
        return timezone.make_aware(datetime.combine(date.fromisoformat(text),time(hour)),timezone.get_current_timezone())

    def register_case(self, case):
        """Passo 3: cadastra estrutura, requisito e comparabilidade fictícios do cenário."""
        C=self.company;code=case['id'];rows=case['leituras'];oldest=min(r['data'] for r in rows)
        support=self.file(code+'-FICTICIO.pdf',demo_pdf(),'application/pdf','reference')
        inspector=self.make(m.Professional,company=C,name='INSPETOR FICTICIO '+code,is_training_record=True)
        engineer=self.make(m.Professional,company=C,name=case['responsavel_ficticio'],is_training_record=True)
        client=self.make(m.Client,company=C,name=case['cliente_ficticio'])
        unit=self.make(m.Unit,company=C,client=client,name='UNIDADE FICTICIA '+case['unidade_ficticia'])
        system=self.make(m.System,company=C,unit=unit,name='SISTEMA FICTICIO '+code)
        asset=self.make(m.Asset,company=C,system=system,tag=case['ativo'],asset_type='Tubulação fictícia')
        nominal=case.get('nominal',{})
        component=self.make(m.AssetComponent,company=C,asset=asset,code=case['componente'],description='Trecho FICTICIO',
            nominal_thickness=Decimal(nominal.get('valor','14')),nominal_unit='mm',nominal_source='Catálogo FICTICIO, separado da referência medida')
        contract=self.make(m.Contract,company=C,client=client,reference=code+'-C',title='CONTRATO FICTICIO',responsible_engineer=engineer)
        project=self.make(m.Project,company=C,contract=contract,code=code+'-P',title='PILOTO SINTETICO '+case['cenario'])
        scope=self.make(m.ProjectAsset,company=C,project=project,asset=asset,module='integrity')
        procedure=self.make(m.ThicknessProcedureVersion,company=C,code=code+'-ME',revision='TESTE-01',
            scope='DEMONSTRACAO, NAO HOMOLOGADO',status='test',days_per_year=365,evidence=support,
            rules={'ficticio':True,'evidence_policy':{'field':{'photos':['point','reading'],'source_required':False},
                                                    'historical':{'photos':['point','reading'],'source_required':True}}})
        instrument=self.make(m.Instrument,company=C,code=code+'-UT',instrument_type='Ultrassom FICTICIO')
        calibration=self.make(m.CalibrationRecord,company=C,instrument=instrument,certificate_number=code+'-CAL-FICTICIO',
            calibrated_on=date.fromisoformat(oldest),valid_until=date.fromisoformat(self.lote['data_base']),issuer='LABORATORIO FICTICIO',file=support)
        iso=self.make(m.Isometric,company=C,asset=asset,code=code+'-ISO',title='ISOMETRICO FICTICIO')
        iso_revision=self.make(m.IsometricRevision,company=C,isometric=iso,revision='01',file=support,issued_on=date.fromisoformat(oldest))
        point=self.make(m.MeasurementPoint,company=C,asset=asset,component=component,code=case['ponto'],display_name='PONTO FICTICIO '+code)
        revision=self.make(m.MeasurementPointRevision,company=C,point=point,revision=1,isometric_revision=iso_revision,
            sheet='1',location='LOCAL FICTICIO',change_reason='Cadastro sintético',effective_on=date.fromisoformat(oldest))
        position=self.make(m.MeasurementPosition,company=C,point=point,code=case['posicao'],angle_degrees=0,display_name='POSICAO FICTICIA')
        series=self.make(m.MeasurementSeries,company=C,position=position,code=case['serie'],started_on=date.fromisoformat(oldest),
            physical_description='Parede FICTICIA contínua',start_reason='Demonstração',procedure=procedure,origin_evidence=support)
        requirement=self.make(m.ThicknessRequirement,company=C,asset=asset,point=point,position=position,
            required_thickness=Decimal(case['requisito']['valor']),unit='mm',revision='TESTE-01',technical_basis='PREMISSA FICTICIA',
            calculation_memory={'ficticio':True,'origem':'Valor de teste, não dimensionamento'},scope_description='Posição fictícia',
            applicable_code='DEMONSTRACAO SEM CODIGO HOMOLOGADO',valid_from=date.fromisoformat(case['requisito']['vigencia_desde']),
            approved_by=engineer,approved_at=timezone.now(),evidence=support)
        conditions={'cenario':'sintetico','codigo':code}
        method=case.get('metodo','UT-SINT');resolution=Decimal(case.get('resolucao_origem','.01'))
        self.make(m.MeasurementSeriesRevision,company=C,series=series,point_revision=revision,sequence=1,
            effective_on=date.fromisoformat(oldest),decision='comparable',method_reference=method,resolution_mm=resolution,
            service_conditions=conditions,reason='EQUIVALENCIA FICTICIA PARA TESTE',evidence=support,reviewed_by=engineer,reviewed_at=timezone.now())
        contexts={};actual={};captured=[]
        for state in case['estados']:
            # Uma correção só é criada depois de capturar o estado original.
            for row in rows:
                if row['id'] in actual or row['id'] in state['excluir_ids']:continue
                if row['execucao'] not in contexts:
                    when=self.moment(row['data'])
                    campaign=self.make(m.Campaign,company=C,project=project,code=code+'-'+row['data'],title='CAMPANHA FICTICIA',
                        coverage='full',planned_start=when.date(),planned_end=when.date())
                    campaign_asset=self.make(m.CampaignAsset,company=C,campaign=campaign,project_asset=scope,asset=asset,
                        selected=True,thickness_required=True,inspector=inspector,planned_at=when)
                    inspection=self.make(m.Inspection,company=C,campaign_asset=campaign_asset,asset=asset,modality='thickness',
                        status='in_progress',planned_at=when,inspected_at=when,inspector=inspector)
                    execution=self.make(m.InspectionExecution,company=C,inspection=inspection,sequence=1,kind='initial',observed_at=when,
                        inspector=inspector,status='in_progress',procedure_reference=procedure.code,procedure_revision=procedure.revision)
                    equipment=self.make(m.ExecutionInstrument,company=C,execution=execution,instrument=instrument,calibration=calibration,
                        purpose='ME FICTICIA',verification='Sem validade metrológica; demonstração')
                    contexts[row['execucao']]=(execution,equipment)
                execution,equipment=contexts[row['execucao']]
                values=dict(company=C,execution=execution,position=position,point_revision=revision,series=series,
                    value=Decimal(row['valor']),unit='mm',measured_at=self.moment(row['data']),measured_by=inspector,
                    instrument_use=equipment,origin='historical' if row['data']<self.lote['data_base'] else 'field',
                    source_evidence=support,source={'sintetico':True,'lote':self.lote['identificacao'],'leitura_id':row['id']},
                    original_resolution=resolution,method_reference=method,service_conditions=conditions)
                if row.get('corrige'):
                    values.update(corrects=actual[row['corrige']],correction_reason=row['motivo_simulado'],
                        correction_evidence=support,correction_proposed_by=inspector,correction_proposed_at=timezone.now())
                reading,_=register_reading(actor=self.actor,procedure_id=procedure.pk,**values)
                actual[row['id']]=reading
                for purpose in ('point','reading'):
                    content=demo_png(row['valor'] if purpose=='reading' else '')
                    evidence=self.file(row['id']+'-'+purpose+'-FICTICIO.png',content,'image/png','evidence')
                    self.make(m.InspectionPhoto,company=C,execution=execution,point=point,reading=reading,file=evidence,
                        purpose=purpose,caption='IMAGEM FICTICIA - NAO REPRESENTA MEDICAO REAL',captured_at=self.moment(row['data']),captured_by=inspector)
                valid=row['decisao_simulada']=='valid'
                register_reading_review(actor=self.actor,procedure_id=procedure.pk,company=C,reading=reading,
                    decision=row['decisao_simulada'],representative=valid,comparable=valid,
                    baseline_approved=valid and row['referencia_inicial_aprovada_no_cenario'],
                    correction_approved=valid and bool(row.get('corrige')),reviewer=engineer,reviewed_at=timezone.now(),
                    reason='DECISAO FICTICIA - '+row['motivo_simulado'],evidence=support)
            batch=calculate_series(series_id=series.pk,actor=self.actor)
            latest_execution=contexts[max(rows,key=lambda r:r['data'])['execucao']][0]
            calculation=next(c for c in batch['calculations'] if c.reading.execution_id==latest_execution.pk)
            if state['id']=='antes_correcao':
                self.make(m.ThicknessCalculationReview,company=C,calculation=calculation,sequence=1,reviewer=engineer,
                    reviewed_at=timezone.now(),decision='attention',conclusion='REVISAO FICTICIA; procedimento em teste. Sem liberação operacional.',evidence=support)
            captured.append(self.capture(case,state,calculation,actual,asset,series))
        return captured

    def capture(self, case, state, calculation, actual, asset, series):
        """Passo 4: captura o resultado persistido, não copia o esperado para o sistema."""
        snapshot=calculation.result_snapshot;expected=state['esperado'];diff=[]
        source_id=next(key for key,obj in actual.items() if obj.pk==calculation.reading_id)
        if source_id!=expected['leitura_utilizada']:diff.append('leitura_utilizada')
        for field,target in expected['exact'].items():
            observed=snapshot['exact'].get(field)
            a=None if target is None else Fraction(int(target['numerador']),int(target['denominador']))
            b=None if observed is None else Fraction(int(observed['numerator']),int(observed['denominator']))
            if a!=b:diff.append(field)
        for field in ('dimensional','trend','life_triage_days'):
            if getattr(calculation,field)!=expected[field]:diff.append(field)
        return {'cenario_id':case['id'],'cenario':case['cenario'],'estado':state['id'],
            'esperado':expected,'sistema':{k:snapshot.get(k) for k in ('margin_mm','loss_percent','short_rate_mm_year',
                'long_rate_mm_year','triage_rate_mm_year','life_triage_days','dimensional','trend')},
            'leitura_utilizada':source_id,'leitura_uuid':str(calculation.reading_id),'calculo_uuid':str(calculation.pk),
            'serie_uuid':str(series.pk),'ativo_uuid':str(asset.pk),'leituras_uuid':{k:str(v.pk) for k,v in actual.items()},
            'snapshot_sistema':snapshot,'divergencias':diff,
            'status':'DIVERGENTE' if diff else 'COINCIDE_NA_EXECUCAO_SINTETICA',
            'aceite_engenharia':'PENDENTE',
            'admin_calculo':reverse('admin:sistema_pires_thicknesscalculation_change',args=[calculation.pk]),
            'admin_ativo':reverse('admin:sistema_pires_asset_change',args=[asset.pk]),
            'nova_revisao_tecnica_pendente':state['id']=='apos_correcao' and not calculation.technical_reviews.exists()}

    def export(self, result, base):
        """Passo 5: salva JSON, CSV e TXT no diretório de saída, com IDs e links do Admin."""
        folder=base/str(uuid.uuid5(NAMESPACE,self.lote['identificacao']));folder.mkdir(parents=True,exist_ok=True)
        (folder/'cadastro_realizado.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        fields=['cenario_id','cenario','estado','leitura_esperada','sistema_leitura_utilizada','leitura_uuid','calculo_uuid']
        metrics=['margin_mm','loss_percent','short_rate_mm_year','long_rate_mm_year','triage_rate_mm_year','life_triage_days','dimensional','trend']
        fields += ['esperado_'+k for k in metrics]+['sistema_'+k for k in metrics]+['divergencia','status','parecer_engenharia','responsavel_codigo','data_parecer','admin_calculo']
        with (folder/'conferencia_preenchida.csv').open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=fields,delimiter=';');writer.writeheader()
            for row in result['resultados']:
                exp=row['esperado'];data={k:row[k] for k in ['cenario_id','cenario','estado','leitura_uuid','calculo_uuid','status','admin_calculo']}
                data.update(leitura_esperada=exp['leitura_utilizada'],sistema_leitura_utilizada=row['leitura_utilizada'],divergencia=', '.join(row['divergencias']))
                for metric in metrics:
                    data['esperado_'+metric]=exp['consulta'].get(metric,exp.get(metric))
                    data['sistema_'+metric]=row['sistema'][metric]
                writer.writerow(data)
        lines=['CADASTRO SINTETICO DE ME',result['company_name'],'Lote: '+result['lote'],'Empresa UUID: '+result['company_id'],
               'Criado em: '+result['criado_em'],'Admin: '+result['company_admin'],
               'Aceite técnico PENDENTE. Nenhum relatório oficial foi emitido.','']
        for row in result['resultados']:
            lines += [row['cenario_id']+' / '+row['estado']+': '+row['status'],
                      'Cálculo: '+row['calculo_uuid'],'Admin: '+row['admin_calculo']]
        (folder/'cadastro_lote.txt').write_text('\n'.join(lines)+'\n',encoding='utf-8')
        return folder
