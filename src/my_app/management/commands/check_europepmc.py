from my_app.management.provider_check import ProviderCheckCommand
from my_app.services.data_providers import EuropePMCProvider


class Command(ProviderCheckCommand):
    help = "Check Europe PMC connectivity and fetch a reference citation."
    provider_class = EuropePMCProvider
    query = "EXT_ID:33782057 AND SRC:MED"
