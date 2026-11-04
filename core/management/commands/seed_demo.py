from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Seed skeleton for demo accounts and products (PRD 12.4).'

    def handle(self, *args, **options):
        self.stdout.write('Seed script skeleton: not yet implemented.')
        # TODO: create admin 09000000000; buyers 09000000001..003;
        # sellers 09000000011 (Glow Room), 09000000012 (Midnight Bites), 09000000013 (pending);
        # ~8 products including Last Item Demo (stock_on_hand=1), one stock 0, one inactive.
        self.stdout.write('Done (skeleton).')
