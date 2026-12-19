import os
from xml.etree.ElementTree import ParseError

from django.core.management.base import BaseCommand, CommandError

from my_app.services.data_providers import DataProvider, ProviderError


class ProviderCheckCommand(BaseCommand):
    provider_class: type[DataProvider]
    query: str
    required_env: tuple[str, ...] = ()
    optional_env: tuple[str, ...] = ()

    def handle(self, *args, **options):
        provider = self.provider_class()
        for name in self.required_env:
            if not os.getenv(name, "").strip():
                raise CommandError(f"{name} is required and is not set.")
            self.stdout.write(f"{name} is set.")

        for name in self.optional_env:
            status = "not set"
            if os.getenv(name, "").strip():
                status = "set"
            self.stdout.write(f"{name} is {status} (optional).")

        try:
            results = provider.search(self.query)
        except ProviderError as exc:
            raise CommandError(
                f"{provider.source.label} check failed: {exc}"
            ) from None
        except (KeyError, TypeError, ValueError, ParseError):
            raise CommandError(
                f"{provider.source.label} check failed: unexpected response format."
            ) from None

        if not results.citations:
            raise CommandError(
                f"{provider.source.label} returned no citations for the reference query."
            )
        self.stdout.write(
            self.style.SUCCESS(
                f"{provider.source.label} check passed. Retrieved "
                f"{len(results.citations)} citation(s)."
            )
        )
