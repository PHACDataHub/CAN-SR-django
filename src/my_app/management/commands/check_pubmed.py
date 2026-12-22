from my_app.management.provider_check import ProviderCheckCommand
from my_app.services.data_providers import PubMedProvider


class Command(ProviderCheckCommand):
    help = "Check PubMed configuration and fetch a reference citation."
    provider_class = PubMedProvider
    query = "33782057[pmid]"
    optional_env = ("NCBI_API_KEY",)
