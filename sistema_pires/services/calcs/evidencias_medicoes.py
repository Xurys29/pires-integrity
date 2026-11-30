"""Exigências documentais por procedimento/origem, na validação da leitura.

Usa ThicknessProcedureVersion.rules, já versionado: não cria campos ou migrations.
Rascunhos/leituras brutas continuam aceitando uploads posteriores.
"""
from django.core.exceptions import ValidationError

DEFAULT_POLICY = {
    'field': {'photos': ['point', 'reading'], 'source_required': False},
    'historical': {'photos': [], 'source_required': True},
}
PHOTO_LABELS = {'point': 'foto do ponto/local', 'reading': 'foto da leitura'}


def evidence_requirements(reading):
    """Resolve as exigências da origem na versão de procedimento da série."""
    procedure = reading.series.procedure if reading.series_id and reading.series.procedure_id else None
    rules = procedure.rules if procedure else {}
    if not isinstance(rules, dict):
        raise ValidationError({'reading': 'Regras do procedimento inválidas; revisar a configuração de evidências.'})
    policy = rules.get('evidence_policy', DEFAULT_POLICY)
    if not isinstance(policy, dict) or reading.origin not in policy:
        raise ValidationError({'reading': 'Falta política de evidências para esta origem no procedimento.'})
    spec = policy[reading.origin]
    if not isinstance(spec, dict) or set(spec) != {'photos', 'source_required'}:
        raise ValidationError({'reading': 'Informe photos e source_required na política de evidências.'})
    photos = spec['photos']
    if (not isinstance(photos, list) or any(not isinstance(p, str) or p not in PHOTO_LABELS for p in photos)
            or len(set(photos)) != len(photos) or type(spec['source_required']) is not bool):
        raise ValidationError({'reading': 'Política de evidências inválida; não foi aplicada uma dispensa automática.'})
    return spec


def validate_reading_evidence(reading):
    """Bloqueia aprovação sem evidências contextuais, mesmo fora do Admin."""
    spec = evidence_requirements(reading)
    missing = []
    if spec['source_required'] and not (reading.source_evidence_id or reading.source):
        missing.append('origem documentada')
    # Exige vínculo com a própria leitura/execução/ponto e arquivo de imagem.
    # Foto de outra leitura ou foto ilustrativa não satisfaz a obrigação.
    photos = reading.photos.filter(company_id=reading.company_id,
        execution_id=reading.execution_id, point_id=reading.position.point_id,
        file__company_id=reading.company_id, file__mime_type__startswith='image/')
    present = set(photos.values_list('purpose', flat=True))
    missing.extend(PHOTO_LABELS[p] for p in spec['photos'] if p not in present)
    if missing:
        raise ValidationError({'reading': 'Validação bloqueada. Evidências obrigatórias ausentes: '
                               + ', '.join(missing) + '. Salve a leitura e anexe as evidências antes de validar.'})
