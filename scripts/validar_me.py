"""Registra versão, banco e resultados para a engenharia. Executar na raiz do projeto."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone


def write_text_report(report, output, text_path):
    """Reúne ambiente, identificação e saída dos testes em um TXT legível."""
    lines = [
        'PIRES INTEGRIDADE - VALIDACAO DO MODULO DE ESPESSURA',
        '=' * 65,
        'Inicio (UTC): ' + report['inicio_utc'],
        'Fim (UTC): ' + report.get('fim_utc', 'Ainda não concluída'),
        'Resultado: ' + report.get('resultado', 'Em execução'),
        'Aceite tecnico: ' + report.get('aceite_tecnico', 'Pendente da engenharia'),
        '', 'AMBIENTE',
        'Python: ' + report['python'],
        'Banco: ' + report.get('banco', 'Não identificado'),
        'Versao do banco: ' + report.get('versao_banco', 'Não disponível'),
    ]
    for name, version in report['pacotes'].items():
        lines.append(name + ': ' + (version or 'Não instalado'))
    lines.extend(['', 'IDENTIFICACAO DO CODIGO',
        'Commit: ' + (report.get('commit') or 'Não disponível'),
        'Alteracoes Git: ' + ('Não disponível' if report.get('alteracoes_git') is None
                             else report['alteracoes_git'] or 'Nenhuma alteração informada pelo Git')])
    for name, digest in report['arquivos_sha256'].items():
        lines.append(name + ': ' + digest)
    if report.get('pendencia'):
        lines.extend(['', 'PENDENCIA', report['pendencia']])
    for execution in report.get('execucoes', []):
        lines.extend(['', '=' * 65, 'EXECUCAO: ' + execution['nome'],
                      'Comando: ' + ' '.join(execution['comando']),
                      'Codigo de saida: ' + str(execution['codigo_saida']),
                      '-' * 65])
        logfile = output / execution['log']
        if logfile.is_file():
            lines.append(logfile.read_text(encoding='utf-8', errors='replace'))
        else:
            lines.append('Arquivo de saída não encontrado.')
    text_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='output/validacao_me')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    output = Path(args.output)
    if not output.is_absolute(): output = root/output
    output.mkdir(parents=True, exist_ok=True)
    os.chdir(root)
    report = {'inicio_utc': datetime.now(timezone.utc).isoformat(), 'python': sys.version,
              'commit': None, 'alteracoes_git': None, 'pacotes': {}, 'arquivos_sha256': {}}
    for package in ('Django', 'psycopg', 'djangorestframework', 'django-axes'):
        try: report['pacotes'][package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError: report['pacotes'][package] = None
    for command, key in [(['git','rev-parse','HEAD'],'commit'), (['git','status','--short'],'alteracoes_git')]:
        try:
            process = subprocess.run(command, cwd=root, capture_output=True, text=True)
            if process.returncode == 0: report[key] = process.stdout.strip()
        except FileNotFoundError: pass
    # Inclui os fontes relevantes, sem ler .env, chaves ou credenciais.
    paths = [root/'sistema_pires/models.py', root/'sistema_pires/admin.py',
             *sorted((root/'sistema_pires/services/calcs').glob('*.py')),
             *sorted((root/'tests').rglob('*.py')),
             root/'sistema_pires/static/sistema_pires/admin/thickness_series.js']
    for path in paths:
        if path.is_file(): report['arquivos_sha256'][str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    report_path = output/'resumo.json'
    # UTC e microssegundos evitam misturar relatórios de execuções consecutivas.
    stamp = datetime.now(timezone.utc).strftime('%Y-%m-%d_%H-%M-%S_%f')
    text_path = output / ('validacao_' + stamp + '.txt')
    def save():
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        write_text_report(report, output, text_path)
    print('Relatório TXT: ' + str(text_path), flush=True)
    save()
    try:
        os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'pires_integrity.settings')
        sys.path.insert(0,str(root))
        import django
        django.setup()
        from django.db import connection
        report['banco'] = connection.vendor
        if connection.vendor != 'postgresql':
            report['pendencia'] = 'Esta confirmação exige PostgreSQL; nenhuma suíte foi iniciada.'
            report['resultado'] = 'nao_executado'
            report['fim_utc'] = datetime.now(timezone.utc).isoformat()
            save(); print(report['pendencia']); return 2
        with connection.cursor() as cursor:
            cursor.execute('SELECT version()'); report['versao_banco'] = cursor.fetchone()[0]
    except Exception as exc:
        report['pendencia'] = 'Não foi possível inicializar o projeto/banco: '+type(exc).__name__
        report['resultado'] = 'nao_executado'
        report['fim_utc'] = datetime.now(timezone.utc).isoformat()
        save(); print(report['pendencia']); return 2
    targets = [
        ('regressoes', [
            'tests.test_fluxos_models_admin.FluxosModelsAdminTests.test_seletor_series_contextual',
            'tests.test_fluxos_models_admin.FluxosModelsAdminTests.test_validacao_exige_fotos']),
        ('suite_completa', ['tests'])]
    report['execucoes'] = []
    for label, tests in targets:
        command = [sys.executable,'manage.py','test',*tests,'--noinput','--verbosity','2']
        logfile = output/(label+'.log')
        print('Executando '+label+'; resultado em '+str(logfile),flush=True)
        with logfile.open('w',encoding='utf-8') as stream:
            try:
                process = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT)
                returncode = process.returncode
            except OSError as exc:
                stream.write('Falha ao iniciar os testes: ' + type(exc).__name__ + ': ' + str(exc) + '\n')
                returncode = 2
        report['execucoes'].append({'nome': label,'comando': command,
                                   'codigo_saida': returncode,'log': logfile.name})
        save()
    report['fim_utc'] = datetime.now(timezone.utc).isoformat()
    report['resultado'] = 'aprovado_nos_testes' if all(x['codigo_saida']==0 for x in report['execucoes']) else 'falhou'
    report['aceite_tecnico'] = 'pendente_da_engenharia'
    save(); print('Relatório final: ' + str(text_path))
    return 0 if report['resultado']=='aprovado_nos_testes' else 1


if __name__ == '__main__':
    sys.exit(main())
