"""Gera lote sintético de ME e CSVs de conferência; não grava no banco.

Faker gera apenas nomes/códigos fictícios. Os cenários técnicos são explícitos.
O cálculo esperado é independente do motor. Resultados da plataforma ficam vazios.
"""
import argparse
import csv
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
import importlib.util
import json
from pathlib import Path
import sys
try:
    from faker import Faker, VERSION as FAKER_VERSION
except ImportError:
    raise SystemExit('Instale a dependência de desenvolvimento: python -m pip install Faker')


def fraction(value):
    """Representa exatamente um valor decimal fornecido como texto."""
    return Fraction(Decimal(value))


def exact(value):
    """Serializa a fração sem perda de precisão."""
    return None if value is None else {'numerador': str(value.numerator), 'denominador': str(value.denominator)}


def decimal_text(value, places=12):
    """Representação para consulta; não governa a conta ou a classificação."""
    if value is None:
        return ''
    with localcontext() as context:
        context.prec = 100
        result = Decimal(value.numerator)/Decimal(value.denominator)
        return format(result, f'.{places}f')


def leitura(case_id, key, value, when, *, valid=True, baseline=False, corrects=None):
    """Especifica uma leitura e a decisão simulada; não cria aprovação real."""
    return {'id': f'{case_id}-{key}', 'papel': key, 'valor': value, 'unidade': 'mm',
        'data': when.isoformat(), 'execucao': f'{case_id}-EXEC-{when.isoformat()}',
        'decisao_simulada': 'valid' if valid else 'invalid', 'representativa': valid,
        'comparavel': True, 'referencia_inicial_aprovada_no_cenario': baseline,
        'corrige': corrects, 'aprovacao_real': None,
        'motivo_simulado': 'Discrepância invalidada após conferência fictícia' if not valid else 'Leitura representativa no cenário sintético'}


def gerar_lote(seed, base):
    """Passo 1: cria sete cenários reproduzíveis, incluindo antes/depois da correção."""
    fake = Faker('pt_BR'); fake.seed_instance(seed)
    specifications = [
        ('normal', 'Normal com taxas distintas', '12.43', '11.17', '10.29', '8', 700, 103),
        ('sem_historico', 'Sem histórico suficiente', None, None, '9.20', '8', None, None),
        ('repetidas', 'Leituras repetidas válidas e uma invalidada', '12.20', '11.80', '11.20', '9.50', 900, 260),
        ('aumento', 'Atual maior que as referências', '10.20', '10.10', '10.40', '8', 810, 217),
        ('no_limite', 'Atual igual à requerida', '9.20', '8.40', '8', '8', 612, 204),
        ('abaixo', 'Atual abaixo da requerida', '10.20', '9.10', '7.93', '8', 601, 117),
        ('correcao', 'Correção após revisão', '10', '9.50', '9', '8', 730, 365),
    ]
    cases = []
    for number, (kind, title, initial, previous, current, required, long_days, short_days) in enumerate(specifications, 1):
        code = f'ME-SINT-{number:02d}'
        rows = []
        if initial is not None:
            rows.append(leitura(code, 'inicial', initial, base-timedelta(days=long_days), baseline=True))
        if previous is not None:
            rows.append(leitura(code, 'anterior', previous, base-timedelta(days=short_days)))
        if kind == 'repetidas':
            for i, (value, valid) in enumerate([('11.40', True), ('11.20', True), ('11.30', True), ('9.00', False)], 1):
                rows.append(leitura(code, f'atual_{i}', value, base, valid=valid))
        else:
            rows.append(leitura(code, 'atual', current, base))
        states = [{'id': 'principal', 'descricao': title, 'excluir_ids': []}]
        if kind == 'correcao':
            original = rows[-1]
            correction = leitura(code, 'correcao', '8.90', base, corrects=original['id'])
            correction['motivo_simulado'] = 'Correção fictícia de transcrição; original preservado'
            correction['autor_codigo'] = f'PROF-SINT-{number:02d}'
            correction['data_proposta'] = base.isoformat()+'T11:00:00-03:00'
            correction['aprovacao_simulada_em'] = base.isoformat()+'T12:00:00-03:00'
            original['revisao_simulada_em'] = base.isoformat()+'T10:00:00-03:00'
            rows.append(correction)
            states = [
                {'id': 'antes_correcao', 'descricao': 'Original revisado, antes da correção', 'excluir_ids': [correction['id']]},
                {'id': 'apos_correcao', 'descricao': 'Nova correção aprovada no cenário; resultado anterior preservado', 'excluir_ids': [original['id']]},
            ]
        case = {'id': code, 'tipo': kind, 'cenario': title, 'ficticio': True,
            'cliente_ficticio': 'SINTÉTICO - '+fake.company(), 'unidade_ficticia': fake.city(),
            'responsavel_ficticio': 'FICTÍCIO - '+fake.name(), 'ativo': f'TAG-SINT-{number:03d}',
            'componente': 'TRECHO-A', 'ponto': 'P01', 'posicao': '0G', 'serie': f'{code}-SERIE-01',
            'nominal': {'valor': '14.00', 'unidade': 'mm', 'origem': 'Catálogo fictício; não participa dos cálculos'},
            'metodo': 'UT-SINT', 'resolucao_origem': '0.01', 'condicao_servico': 'DEMONSTRACAO',
            'isometrico': {'codigo': f'ISO-SINT-{number:02d}', 'revisao': '01', 'folha': '1',
                'localizacao': 'Trecho e posição fictícios, sem representação de equipamento real'},
            'instrumento': {'codigo': f'UT-SINT-{number:02d}', 'tipo': 'Ultrassom fictício',
                'calibracao_simulada_desde': (base-timedelta(days=1100)).isoformat(),
                'calibracao_simulada_ate': (base+timedelta(days=365)).isoformat(),
                'certificado_real': None},
            'procedimento': {'codigo': 'ME-SINT', 'revisao': 'TESTE-01', 'situacao': 'NAO_HOMOLOGADO'},
            'requisito': {'valor': required, 'unidade': 'mm', 'origem': 'Premissa fictícia de teste',
                'memoria': 'Valor fornecido para exercitar o software; não é dimensionamento de equipamento',
                'vigencia_desde': (base-timedelta(days=1000)).isoformat(),
                'aprovado_apenas_como_premissa_do_cenario': True, 'aprovacao_real': None},
            'premissas': ['Mesma posição e parede física', 'Mesmo método e condição de serviço',
                'Comparabilidade aceita exclusivamente para simulação', 'Dias corridos divididos por 365'],
            'evidencias': {'situacao': 'A_PREPARAR_NA_BASE_DE_TESTE',
                'necessarias': ['foto do ponto/local', 'foto da leitura'], 'arquivos_existentes': []},
            'leituras': rows, 'estados': states, 'aceite_engenharia': 'PENDENTE'}
        cases.append(case)
    return {'identificacao': f'LOTE-ME-SINT-{base.isoformat()}-{seed}', 'seed': seed,
        'data_base': base.isoformat(), 'faker_version': FAKER_VERSION, 'origem': 'SINTETICA',
        'casos': cases, 'aviso': 'Dados de demonstração. Nenhum cadastro, upload ou aprovação real foi criado.'}


def selecionar(case, state, base):
    """Passo 2: explicita as leituras escolhidas segundo as premissas do cenário."""
    available = [r for r in case['leituras'] if r['id'] not in state['excluir_ids']
                 and r['decisao_simulada'] == 'valid' and r['representativa'] and r['comparavel']]
    current = min((r for r in available if r['data'] == base.isoformat()), key=lambda r: fraction(r['valor']))
    older = [r for r in available if r['data'] < current['data']]
    previous = max(older, key=lambda r: r['data']) if older else None
    baselines = [r for r in older if r['referencia_inicial_aprovada_no_cenario']]
    initial = min(baselines, key=lambda r: r['data']) if baselines else None
    return current, previous, initial


def esperado(case, state, base):
    """Passo 3: calcula o esperado sem importar nem chamar o motor da plataforma."""
    current, previous, initial = selecionar(case, state, base)
    c, req = fraction(current['valor']), fraction(case['requisito']['valor'])
    margin = c-req
    short_days = (base-date.fromisoformat(previous['data'])).days if previous else None
    long_days = (base-date.fromisoformat(initial['data'])).days if initial else None
    short = (fraction(previous['valor'])-c)*365/short_days if previous else None
    long = (fraction(initial['valor'])-c)*365/long_days if initial else None
    loss = (fraction(initial['valor'])-c)*100/fraction(initial['valor']) if initial else None
    positives = [v for v in (short, long) if v is not None and v > 0]
    rate = max(positives) if positives else None
    life = (365*margin/rate) if margin > 0 and rate is not None else None
    trend = 'insufficient' if short is None and long is None else 'review' if any(v is not None and v < 0 for v in (short, long)) else 'loss' if positives else 'zero'
    values = {'margin_mm': margin, 'loss_percent': loss, 'short_rate_mm_year': short,
              'long_rate_mm_year': long, 'triage_rate_mm_year': rate}
    result = {'leitura_utilizada': current['id'], 'anterior': previous['id'] if previous else None,
        'inicial': initial['id'] if initial else None,
        'motivo_selecao': 'Menor leitura válida, representativa e comparável da execução; correção formal substitui apenas para a simulação do estado correspondente',
        'exact': {key: exact(value) for key, value in values.items()},
        'consulta': {key: decimal_text(value) for key, value in values.items()},
        'life_triage_days': None if life is None else life.numerator//life.denominator,
        'dimensional': 'above' if margin > 0 else 'limit' if margin == 0 else 'below', 'trend': trend,
        'resultado_sistema': None, 'divergencia_sistema': None, 'status': 'PENDENTE_EXECUCAO_NA_PLATAFORMA'}
    return result


def conferir_motor(lote, base, path):
    """Opcional: compara somente a matemática do motor, sem validar cadastro/revisões."""
    spec = importlib.util.spec_from_file_location('motor_me_conferencia', path)
    if spec is None or spec.loader is None:
        raise ValueError('Arquivo do motor não encontrado')
    module = importlib.util.module_from_spec(spec); sys.modules[spec.name] = module; spec.loader.exec_module(module)
    checks = []
    for case in lote['casos']:
        for state in case['estados']:
            selected = selecionar(case, state, base)
            def reading(row):
                return None if row is None else module.ReadingValue(Decimal(row['valor']), date.fromisoformat(row['data']), 'mm', row['id'])
            current, previous, initial = map(reading, selected)
            system = module.calculate_thickness(current=current, previous=previous, initial=initial,
                                                required=Decimal(case['requisito']['valor']))
            expected = state['esperado']
            differences = []
            for field, rational in expected['exact'].items():
                actual = system['exact'][field]
                target = None if rational is None else Fraction(int(rational['numerador']), int(rational['denominador']))
                observed = None if actual is None else Fraction(int(actual['numerator']), int(actual['denominator']))
                if observed != target: differences.append(field)
            for field in ('dimensional', 'trend', 'life_triage_days'):
                if system[field] != expected[field]: differences.append(field)
            checks.append({'cenario': case['id'], 'estado': state['id'], 'divergencias': differences})
    return {'escopo': 'SOMENTE_MOTOR_MATEMATICO; seleção e revisão foram premissas, não chamadas aos serviços',
        'comparacoes': checks, 'todos_coincidem': all(not item['divergencias'] for item in checks)}


def escrever_csv(path, headers, rows):
    """Passo 4: exporta CSV UTF-8 com BOM e separador ponto e vírgula para conferência."""
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream, delimiter=';'); writer.writerow(headers); writer.writerows(rows)


def main():
    """Orquestrador: gerar, calcular esperado, exportar e opcionalmente conferir matemática."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=30112026)
    parser.add_argument('--data-base', type=date.fromisoformat, default=date.today())
    parser.add_argument('--saida', type=Path, default=Path('output/lote_me_sintetico'))
    parser.add_argument('--conferir-motor', action='store_true')
    parser.add_argument('--motor', type=Path, default=Path('sistema_pires/services/calcs/calculos_espessura.py'))
    args = parser.parse_args()
    lote = gerar_lote(args.seed, args.data_base)
    comparison, readings = [], []
    for case in lote['casos']:
        for row in case['leituras']:
            readings.append([case['id'], case['tipo'], case['ativo'], case['ponto'], case['posicao'], case['serie'],
                row['id'], row['execucao'], row['data'], row['valor'], row['unidade'],
                row['decisao_simulada'], row['motivo_simulado'], row['corrige'] or '', 'FICTICIO'])
        for state in case['estados']:
            result = esperado(case, state, args.data_base); state['esperado'] = result
            v = result['consulta']
            comparison.append([case['id'], case['cenario'], state['id'], result['leitura_utilizada'],
                case['requisito']['valor'], v['margin_mm'], v['loss_percent'], v['short_rate_mm_year'],
                v['long_rate_mm_year'], v['triage_rate_mm_year'],
                '' if result['life_triage_days'] is None else result['life_triage_days'],
                result['dimensional'], result['trend'], '', '', '', '', '', '', '', '', '',
                'PENDENTE_EXECUCAO_NA_PLATAFORMA', '', '', '', 'FICTICIO'])
    args.saida.mkdir(parents=True, exist_ok=True)
    (args.saida/'lote_me.json').write_text(json.dumps(lote, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    escrever_csv(args.saida/'leituras.csv', ['cenario_id','cenario_tipo','ativo','ponto','posicao','serie','leitura_id',
        'execucao','data','espessura','unidade','decisao_simulada','motivo_simulado','corrige','origem'], readings)
    escrever_csv(args.saida/'conferencia.csv', ['cenario_id','cenario','estado','leitura_esperada','requerida_mm',
        'esperado_saldo_mm','esperado_perda_pct','esperado_taxa_curta_mm_ano','esperado_taxa_longa_mm_ano',
        'esperado_taxa_triagem_mm_ano','esperado_vida_dias','esperado_dimensional','esperado_tendencia',
        'sistema_leitura_utilizada','sistema_saldo_mm','sistema_perda_pct','sistema_taxa_curta_mm_ano',
        'sistema_taxa_longa_mm_ano','sistema_vida_dias','sistema_dimensional','sistema_tendencia',
        'divergencia_observada','status_conferencia','parecer_engenharia','responsavel_codigo','data_parecer','origem'], comparison)
    (args.saida/'INSTRUCOES.txt').write_text(
        'LOTE SINTETICO DE ME\n'
        '7 cenários e 8 estados de resultado, incluindo antes/depois da correção.\n'
        'Nenhum registro foi criado no banco. Anexos devem ser preparados e identificados como fictícios na base isolada.\n'
        'Os resultados esperados pressupõem validação e comparabilidade fictícias para o cenário, sem homologação real.\n'
        'conferencia.csv: resultados da plataforma, divergência e parecer estão vazios de propósito.\n'
        'Abra/importando CSV como UTF-8, separador ; e decimal . . Célula vazia de vida não significa zero.\n'
        'lote_me.json preserva entradas e frações exatas. Não classificar usando os valores arredondados do CSV.\n'
        'Preencha sistema_* somente após cadastrar, validar e consultar a plataforma. Registre o commit e os IDs reais usados.\n'
        'Uma eventual conferencia_motor.json compara apenas a matemática; não preenche a coluna da plataforma nem prova seu fluxo.\n'
        'Datas distintas na mesma posição formam histórico; leituras da mesma execução/data não geram taxas entre si.\n', encoding='utf-8')
    if args.conferir_motor:
        check = conferir_motor(lote, args.data_base, args.motor)
        (args.saida/'conferencia_motor.json').write_text(json.dumps(check, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        if not check['todos_coincidem']:
            print('Divergências matemáticas encontradas. Consulte conferencia_motor.json.'); return 1
    print(f'Lote gerado: {len(lote["casos"])} cenários; {len(comparison)} estados; {len(readings)} leituras.')
    print('Saída: '+str(args.saida.resolve()))
    print('Resultados da plataforma e aceite técnico: PENDENTES.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
