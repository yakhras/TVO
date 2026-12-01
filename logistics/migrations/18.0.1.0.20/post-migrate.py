import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Container line Destination Country is now related (stored) to the
    container's. Odoo does not recompute an existing column that becomes
    related, so copy the container value onto its lines."""
    cr.execute("""
        UPDATE logistics_container_line l
        SET destination_country_id = c.destination_country_id
        FROM logistics_container c
        WHERE c.id = l.container_id
          AND l.destination_country_id IS DISTINCT FROM c.destination_country_id
    """)
    _logger.info("logistics: synced destination country on %s container lines", cr.rowcount)
