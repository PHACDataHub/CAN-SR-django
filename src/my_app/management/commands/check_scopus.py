from my_app.management.provider_check import ProviderCheckCommand
from my_app.services.data_providers import ScopusProvider


class Command(ProviderCheckCommand):
    help = "Check Scopus credentials and fetch a reference citation."
    provider_class = ScopusProvider
    query = "DOI(10.1136/bmj.n71)"
    required_env = ("SCOPUS_API_KEY",)
    optional_env = ("SCOPUS_INST_TOKEN",)
