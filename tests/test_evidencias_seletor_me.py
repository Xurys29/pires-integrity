"""Regressões adicionais: evidência por origem/procedimento e seletor protegido."""
from decimal import Decimal
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, RequestFactory
from django.urls import reverse
from sistema_pires import models as m
from sistema_pires.services.calcs.registro_medicoes import register_reading_review
from . import test_thickness_models as fixtures


class EvidenciasSeletorMETests(TestCase):
    @classmethod
    def setUpTestData(cls):
        """Preparo: estrutura comum, sem leituras nem aprovações fictícias escondidas."""
        fixtures.ThicknessModelTests.setUpTestData.__func__(cls)

    def setUp(self):
        """Preparo: conta administrativa usada só na base isolada dos testes."""
        self.actor = get_user_model().objects.create_superuser(username='regressao_me', password='somente-teste')
        self.client.force_login(self.actor)
        self.request = RequestFactory().get('/admin/')
        self.request.user = self.actor

    def executar_fluxo(self, *passos):
        """Orquestrador: passos explícitos, interrompidos na primeira falha."""
        for passo in passos:
            passo()
            print(f'[OK] {passo.__doc__}', flush=True)

    def _leitura(self, **overrides):
        """Apoio: cria leitura bruta ainda sem fotos; não a aprova automaticamente."""
        data = dict(company=self.company, execution=self.execution, position=self.position,
            point_revision=self.point_revision, series=self.series, value=Decimal('9'), unit='mm',
            measured_at=self.now, measured_by=self.prof,
            sequence=self.execution.readings.count()+1)
        data.update(overrides)
        return m.ThicknessReading.objects.create(**data)

    def _foto(self, reading, purpose, file=None):
        """Apoio: foto fica ligada à leitura, execução e ponto correspondentes."""
        return m.InspectionPhoto.objects.create(company=self.company, execution=reading.execution,
            point=reading.position.point, reading=reading, purpose=purpose, file=file or self.file)

    def _validar(self, reading, **overrides):
        """Apoio: salva evento de validação pelo model, sem passar pelo Admin."""
        data = dict(company=self.company, reading=reading, sequence=reading.reviews.count()+1,
            decision='valid', representative=True, comparable=True,
            reviewer=self.prof, reviewed_at=self.now, reason='Conferência fictícia')
        data.update(overrides)
        return m.ThicknessReadingReview.objects.create(**data)

    def passo_01_rascunho(self):
        """Passo 01: leitura sem fotos é salva como rascunho, sem validação."""
        self.reading = self._leitura()
        self.assertTrue(m.ThicknessReading.objects.filter(pk=self.reading.pk).exists())
        self.assertFalse(self.reading.reviews.exists())

    def passo_02_bloquear_sem_fotos(self):
        """Passo 02: salvar aprovação diretamente também exige as duas fotos de campo."""
        with self.assertRaisesMessage(ValidationError, 'foto do ponto/local'):
            self._validar(self.reading)
        self.assertFalse(self.reading.reviews.exists())

    def passo_03_foto_parcial(self):
        """Passo 03: só foto do ponto não basta quando falta a foto da leitura."""
        self._foto(self.reading, 'point')
        with self.assertRaisesMessage(ValidationError, 'foto da leitura'):
            self._validar(self.reading)

    def passo_04_completar_validar(self):
        """Passo 04: depois do upload faltante, a validação é aceita sem alterar a leitura."""
        self._foto(self.reading, 'reading')
        self.assertEqual(self._validar(self.reading).decision, 'valid')
        self.reading.refresh_from_db()
        self.assertEqual(self.reading.value, Decimal('9'))

    def test_fluxo_rascunho_upload_validacao(self):
        """Orquestra rascunho, bloqueios, complementação e validação."""
        self.executar_fluxo(self.passo_01_rascunho, self.passo_02_bloquear_sem_fotos,
                           self.passo_03_foto_parcial, self.passo_04_completar_validar)

    def test_pendente_e_invalida_nao_exigem_fotos(self):
        """Pendência/invalidação podem registrar falta de evidência sem aprovar a leitura."""
        reading=self._leitura()
        for sequence, decision in enumerate(('pending', 'invalid'), 1):
            event=self._validar(reading, sequence=sequence, decision=decision,
                representative=False, comparable=False)
            self.assertEqual(event.decision, decision)

    def test_fotos_de_outra_leitura_nao_servem(self):
        """Evidências de uma leitura não aprovam outra por coincidirem no ponto."""
        first=self._leitura();second=self._leitura()
        self._foto(first,'point');self._foto(first,'reading')
        with self.assertRaises(ValidationError):self._validar(second)

    def test_pdf_nao_se_passa_por_foto(self):
        """Documento PDF vinculado com propósito de foto não satisfaz evidência de imagem."""
        reading=self._leitura()
        pdf=m.StoredFile.objects.create(company=self.company,file='teste/doc.pdf',original_name='doc.pdf',
            mime_type='application/pdf',size_bytes=10,sha256='b'*64,purpose='evidence')
        self._foto(reading,'point',pdf);self._foto(reading,'reading',pdf)
        with self.assertRaises(ValidationError):self._validar(reading)

    def test_foto_ilustrativa_nao_satisfaz_ponto(self):
        """Foto ilustrativa não substitui os propósitos obrigatórios."""
        reading=self._leitura();self._foto(reading,'reference')
        with self.assertRaises(ValidationError):self._validar(reading)

    def test_historico_documentado_sem_fotos_modernas(self):
        """Histórico documentado pode ser revisado, sem virar referência inicial automaticamente."""
        reading=self._leitura(origin='historical', source={'document':'ME-ORIGEM','page':1})
        self.assertFalse(reading.photos.exists())
        event=self._validar(reading)
        self.assertFalse(event.baseline_approved)

    def test_historico_sem_origem_bloqueado(self):
        """Histórico sem origem documentada não passa na validação técnica."""
        with self.assertRaises(ValidationError):self._validar(self._leitura(origin='historical'))

    def test_historico_referencia_exige_aprovacao_com_evidencia(self):
        """Aprovar referência inicial importada exige evidência na decisão técnica."""
        reading=self._leitura(origin='historical',source_evidence=self.file)
        with self.assertRaises(ValidationError):self._validar(reading,baseline_approved=True)
        event=self._validar(reading,baseline_approved=True,evidence=self.file)
        self.assertTrue(event.baseline_approved)

    def _politica(self, policy):
        """Apoio: escolhe procedimento de teste com política explícita para a série."""
        self.procedure.rules={'evidence_policy':policy};self.procedure.save()
        self.series.procedure=self.procedure;self.series.save()

    def test_politica_especifica_procedimento(self):
        """Exigências explícitas de serviço/origem governam a validação, sem regra global rígida."""
        self._politica({'field':{'photos':['point'],'source_required':True}})
        reading=self._leitura(source_evidence=self.file)
        self._foto(reading,'point')
        self.assertEqual(self._validar(reading).decision,'valid')

    def test_origem_nao_configurada_nao_recebe_dispensa(self):
        """Política explícita incompleta não dispensa automaticamente outra origem."""
        self._politica({'field':{'photos':[],'source_required':False}})
        with self.assertRaises(ValidationError):
            self._validar(self._leitura(origin='historical',source_evidence=self.file))

    def test_configuracao_invalida_bloqueia_sem_erro_500(self):
        """Configuração incorreta produz ValidationError, sem desabilitar o bloqueio."""
        reading=self._leitura()
        policies=[None, [], {'field':{}}, {'field':{'photos':[{}],'source_required':False}},
            {'field':{'photos':['unknown'],'source_required':False}},
            {'field':{'photos':[],'source_required':'false'}}]
        for policy in policies:
            with self.subTest(politica=policy):
                self._politica(policy)
                with self.assertRaises(ValidationError):self._validar(reading)

    def test_servico_nao_contorna_bloqueio(self):
        """Serviço transacional rejeita aprovação sem evidências e não grava evento parcial."""
        reading=self._leitura()
        with self.assertRaises(ValidationError):
            register_reading_review(actor=self.actor,procedure_id=self.procedure.pk,
                reading=reading,decision='valid',representative=True,comparable=True,
                reviewer=self.prof,reviewed_at=self.now,reason='Faltam fotos')
        self.assertFalse(reading.reviews.exists())

    def _url(self):
        """Apoio: endpoint protegido usado pelo JavaScript do seletor."""
        return reverse('admin:sistema_pires_thicknessreading_series_options')

    def test_endpoint_filtra_posicao_empresa(self):
        """Consulta retorna somente séries da empresa e posição selecionadas."""
        other=m.MeasurementPosition.objects.create(company=self.company,point=self.point,code='90')
        foreign=m.MeasurementSeries.objects.create(company=self.company,position=other,code='S90',
            started_on=self.series.started_on,physical_description='Outro local',start_reason='Teste')
        response=self.client.get(self._url(),{'company':self.company.pk,'position':self.position.pk})
        self.assertEqual(response.status_code,200)
        self.assertEqual([x['id'] for x in response.json()['results']],[str(self.series.pk)])
        changed=self.client.get(self._url(),{'company':self.company.pk,'position':other.pk})
        self.assertEqual([x['id'] for x in changed.json()['results']],[str(foreign.pk)])

    def test_endpoint_uuid_invalido(self):
        """UUID incompleto ou inválido não vira consulta ampla nem erro interno."""
        for data in ({},{'company':'invalido','position':str(self.position.pk)}):
            self.assertEqual(self.client.get(self._url(),data).status_code,400)

    def test_endpoint_empresa_incompativel(self):
        """Empresa diferente da posição não expõe séries."""
        other=m.Company.objects.create(name='Outra')
        response=self.client.get(self._url(),{'company':other.pk,'position':self.position.pk})
        self.assertEqual(response.json(),{'results':[]})

    def test_endpoint_staff_sem_escrita(self):
        """Conta staff sem escrita operacional não consulta o endpoint de cadastro."""
        user=get_user_model().objects.create_user(username='staff_seletor',is_staff=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get(self._url()).status_code,403)

    def test_endpoint_nao_aceita_post(self):
        """Endpoint de opções é somente leitura."""
        self.assertEqual(self.client.post(self._url()).status_code,405)

    def test_form_sem_contexto_nao_oferece_series(self):
        """Sem empresa/posição, campo começa vazio e inclui o código de atualização."""
        handler=admin.site._registry[m.ThicknessReading]
        form=handler.get_form(self.request)()
        self.assertFalse(form.fields['series'].queryset.exists())
        self.assertEqual(form.fields['series'].widget.attrs['data-series-url'],self._url())
        self.assertIn('sistema_pires/admin/thickness_series.js',str(handler.media))
        self.assertNotIn('series',handler.autocomplete_fields)

    def test_form_post_adulterado(self):
        """POST de série fora da posição é rejeitado pelo ModelForm mesmo sem JavaScript."""
        other=m.MeasurementPosition.objects.create(company=self.company,point=self.point,code='90')
        handler=admin.site._registry[m.ThicknessReading]
        form=handler.get_form(self.request)(data={'company':str(self.company.pk),
            'position':str(other.pk),'series':str(self.series.pk)})
        self.assertFalse(form.is_valid())
        self.assertIn('series',form.errors)
