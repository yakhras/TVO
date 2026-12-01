import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Container line refs are '<container number>/<agreement>/<seq>', with
    'False' as the number while the container has none. The old sync looked for
    '/False/' instead of a leading 'False/', so refs never got the number once
    it was set: put it in now."""
    cr.execute("""
        UPDATE logistics_container_line l
        SET internal_ref = c.container_number || SUBSTRING(l.internal_ref FROM 6)
        FROM logistics_container c
        WHERE c.id = l.container_id
          AND l.internal_ref LIKE 'False/%'
          AND COALESCE(c.container_number, '') <> ''
    """)
    _logger.info("logistics: set container number in %s container line refs", cr.rowcount)
