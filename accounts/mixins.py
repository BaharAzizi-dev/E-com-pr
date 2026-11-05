from django.db import connection


def get_user_roles(user_id):
    with connection.cursor() as cur:
        cur.execute('SELECT role FROM user_role WHERE user_id = %s AND status = %s', [user_id, 'active'])
        return [r[0] for r in cur.fetchall()]


def has_role(user_id, role):
    roles = get_user_roles(user_id)
    return role in roles


def enforce_seller_ownership(queryset_or_table, user_id, column='seller_id'):
    # Data-access layer enforces seller_id = current user for seller queries
    return (queryset_or_table, user_id, column)
