import time
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from ai_orchestrator.contact_pilot import execute, resolve


class Command(BaseCommand):
    help = "Local Granite banker pilot. Explicitly opt into Brave for one public name and employer."

    def add_arguments(self, parser):
        parser.add_argument("--actor", required=True, type=int)
        parser.add_argument("--public-search", action="store_true")
        parser.add_argument("--benchmark", action="store_true")
        parser.add_argument("prompts", nargs="*")

    def handle(self, actor, public_search, prompts, **kwargs):
        if connection.settings_dict["HOST"] not in ("127.0.0.1", "localhost"):
            raise CommandError("Loopback database required")
        from ai_orchestrator.benchmark_local import api, build_agent, resident, UsageLimits
        user = get_user_model().objects.get(pk=actor)
        model = "granite4:3b"
        agent = None

        def predict(prompt):
            nonlocal agent
            if agent is None:
                agent = build_agent(model)
            value = agent.run_sync(prompt, usage_limits=UsageLimits(request_limit=1)).output
            return value if isinstance(value, tuple) else (value.action, value.name, value.title)

        try:
            if kwargs.get("benchmark"):
                if prompts or public_search:
                    raise CommandError("Benchmark accepts no prompts or public search")
                from ai_orchestrator.contact_benchmark import benchmark
                self.stdout.write(str(benchmark(user, predict)))
                return
            if not prompts:
                raise CommandError("Supply prompts or --benchmark")
            for prompt in prompts:
                result = execute(user, prompt, predict, public_search=public_search)
                if result["status"] in ("history", "count_deals"):
                    _, contact = resolve(user, prompt)
                    expected = set(contact.primary_deals.values_list("pk", flat=True))
                    expected.update(contact.additional_deals.values_list("pk", flat=True))
                    actual = result.get("count", len(result.get("deals", [])))
                    if actual != len(expected) or ("deals" in result and
                            {d["id"] for d in result["deals"]} != expected):
                        raise CommandError("Linked deal reconciliation failed")
                    result = {"status": result["status"], "reconciled": actual}
                self.stdout.write(str(result))
        finally:
            if agent and any(m["name"] == model for m in resident()):
                api("generate", model=model, keep_alive=0, stream=False)
                for _ in range(60):
                    if not any(m["name"] == model for m in resident()):
                        break
                    time.sleep(.5)
                else:
                    raise CommandError("Granite unload timed out")
