"""Preparação explícita de evidências para cenários que não testam sua ausência."""
from sistema_pires import models as m


def attach_required_photos(reading, file):
    """Anexa duas evidências contextuais fictícias antes da revisão positiva."""
    for purpose in ('point', 'reading'):
        m.InspectionPhoto.objects.create(company=reading.company, execution=reading.execution,
            point=reading.position.point, reading=reading, file=file, purpose=purpose)
