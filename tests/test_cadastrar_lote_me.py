"""Fluxo persistente do importador: serviços reais, repetição e reversão em falha."""
from io import StringIO
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from sistema_pires import models as m
from sistema_pires.management.commands.cadastrar_lote_me import demo_png


class CadastroLoteMETests(TestCase):
    def setUp(self):
        """Preparo: arquivos e mídia isolados; conta administrativa só para teste."""
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        setting=override_settings(MEDIA_ROOT=self.root/'media',BASE_DIR=self.root)
        setting.enable();self.addCleanup(setting.disable)
        self.actor=get_user_model().objects.create_superuser(username='demo_import',password='somente-teste')
        self.path=Path(__file__).parent/'fixtures/lote_me_sintetico.json'
        self.output=self.root/'resultados'

    def importar(self, path=None, actor='demo_import'):
        """Apoio: executa o mesmo comando que será usado no container."""
        call_command('cadastrar_lote_me',arquivo=str(path or self.path),usuario=actor,saida=str(self.output),stdout=StringIO())

    def passo_01_cadastrar(self):
        """Passo 01: cadastra todas as leituras e calcula os oito estados reais."""
        self.importar()
        self.assertEqual(m.Company.objects.count(),1)
        self.assertEqual(m.Asset.objects.count(),7)
        self.assertEqual(m.ThicknessReading.objects.count(),23)
        self.assertEqual(m.InspectionPhoto.objects.count(),46)
        self.assertEqual(m.OperationReceipt.objects.count(),1)
        self.assertFalse(m.DocumentRevision.objects.exists())
        self.report=json.loads(next(self.output.rglob('cadastro_realizado.json')).read_text())
        self.assertEqual(len(self.report['resultados']),8)
        self.assertTrue(all(not r['divergencias'] for r in self.report['resultados']))
        self.assertTrue(all(r['status']=='COINCIDE_NA_EXECUCAO_SINTETICA' for r in self.report['resultados']))
        for row in self.report['resultados']:
            calculation=m.ThicknessCalculation.objects.get(pk=row['calculo_uuid'])
            self.assertEqual(calculation.result_snapshot,row['snapshot_sistema'])
        for file in m.StoredFile.objects.all():self.assertTrue(file.file.storage.exists(file.file.name))

    def passo_02_preservar_correcao(self):
        """Passo 02: revisão anterior permanece; correção gera novo cálculo sem revisão técnica."""
        before,after=[r for r in self.report['resultados'] if r['cenario_id']=='ME-SINT-07']
        self.assertEqual(before['sistema']['life_triage_days'],730)
        self.assertEqual(after['sistema']['life_triage_days'],547)
        original=m.ThicknessCalculation.objects.get(pk=before['calculo_uuid'])
        corrected=m.ThicknessCalculation.objects.get(pk=after['calculo_uuid'])
        self.assertEqual(corrected.reading.corrects_id,original.reading_id)
        self.assertTrue(original.technical_reviews.exists())
        self.assertFalse(corrected.technical_reviews.exists())
        self.assertTrue(after['nova_revisao_tecnica_pendente'])

    def passo_03_repetir_sem_duplicar(self):
        """Passo 03: repetir reexporta a mesma evidência, sem duplicar registros ou anexos."""
        old=list(m.ThicknessCalculation.objects.values_list('pk',flat=True))
        files=list(m.StoredFile.objects.values_list('pk',flat=True))
        next(self.output.rglob('conferencia_preenchida.csv')).unlink()
        self.importar()
        self.assertCountEqual(list(m.ThicknessCalculation.objects.values_list('pk',flat=True)),old)
        self.assertCountEqual(list(m.StoredFile.objects.values_list('pk',flat=True)),files)
        self.assertEqual(m.ThicknessReading.objects.count(),23)
        self.assertTrue(next(self.output.rglob('conferencia_preenchida.csv')).exists())

    def executar_fluxo(self,*steps):
        """Orquestrador: passos em ordem; primeira falha interrompe o cenário."""
        for step in steps:
            step();print('[OK] '+step.__doc__,flush=True)

    def test_fluxo_persistencia_correcao_repeticao(self):
        """Executa cadastro completo, histórico e repetição segura."""
        self.executar_fluxo(self.passo_01_cadastrar,self.passo_02_preservar_correcao,self.passo_03_repetir_sem_duplicar)
        data=json.loads(self.path.read_text());data['casos'][0]['cenario']='Conteúdo alterado'
        changed=self.root/'alterado.json';changed.write_text(json.dumps(data))
        with self.assertRaisesMessage(CommandError,'outro conteúdo'):self.importar(changed)
        self.assertEqual(m.ThicknessReading.objects.count(),23)

    def test_falha_reverte_registros_e_anexos(self):
        """Falha durante o cálculo reverte todo o lote e remove arquivos recém-criados."""
        with patch('sistema_pires.management.commands.cadastrar_lote_me.register_reading',side_effect=ValueError('falha simulada')):
            with self.assertRaisesMessage(CommandError,'Cadastro revertido'):self.importar()
        self.assertFalse(m.Company.objects.exists())
        self.assertFalse(m.StoredFile.objects.exists())
        self.assertFalse(any(f.is_file() for f in (self.root/'media').rglob('*')))

    def test_lote_real_recusado(self):
        """O comando demonstrativo não aceita lote real nem cria empresa na recusa."""
        data=json.loads(self.path.read_text());data['origem']='REAL'
        path=self.root/'real.json';path.write_text(json.dumps(data))
        with self.assertRaises(CommandError):self.importar(path)
        self.assertFalse(m.Company.objects.exists())

    def test_usuario_sem_privilegio_recusado(self):
        """Conta comum não pode executar as aprovações fictícias do lote."""
        get_user_model().objects.create_user(username='comum')
        with self.assertRaises(CommandError):self.importar(actor='comum')
        self.assertFalse(m.Company.objects.exists())
