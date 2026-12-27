"""Investigate one ticket: python -m linewatch.agent T012 [--provider anthropic]"""

import argparse
import asyncio

from linewatch import config
from linewatch.agent.providers import provider_factory
from linewatch.agent.runner import investigate, save, tool_server
from linewatch.tickets import after_investigation


async def main(ticket_id: str, provider: str) -> None:
    async with tool_server() as client:
        result = await investigate(client, provider_factory(provider), ticket_id)
    save(result, "manual")
    status = after_investigation(ticket_id, result.handoff)
    if result.plan:
        print(f"Problem: {result.plan.problem}")
    for step in result.steps:
        print(
            f"  {step.step_no:>2}. {step.tool:<18} {step.result_count:>5} results  {step.purpose}"
        )
    if result.report:
        print(result.report.model_dump_json(indent=2))
    print(f"Affected units: {len(result.all_affected)}  Cost: ${result.cost_usd:.4f}")
    print("Handoff: " + ("; ".join(result.handoff_reasons) or "not needed"))
    print(f"Ticket status: {status}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticket_id")
    parser.add_argument("--provider", default=config.PROVIDER, choices=["mock", "anthropic"])
    args = parser.parse_args()
    asyncio.run(main(args.ticket_id, args.provider))
