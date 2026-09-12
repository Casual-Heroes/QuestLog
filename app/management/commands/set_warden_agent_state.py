"""Register and explicitly transition one reviewed Warden agent version."""

from django.core.management.base import BaseCommand, CommandError

from app.db import get_engine
from app.warden import (
    AgentState,
    get_agent_definition,
    register_agent_definition,
    transition_agent,
)


class Command(BaseCommand):
    help = "Human operator command for one explicit Warden agent state transition."

    def add_arguments(self, parser):
        parser.add_argument("agent_id")
        parser.add_argument("state", choices=[state.value for state in AgentState])
        parser.add_argument("--human", required=True)
        parser.add_argument("--reason", required=True)
        parser.add_argument("--approval-id")

    def handle(self, *args, **options):
        human = str(options["human"])
        if not human.startswith("human:"):
            raise CommandError("--human must begin with human:")
        definition = get_agent_definition(options["agent_id"])
        target = AgentState(options["state"])
        with get_engine().begin() as connection:
            register_agent_definition(
                connection, definition, human_actor_id=human,
            )
            transition_agent(
                connection, definition, target=target,
                human_actor_id=human, reason=options["reason"],
                approval_id=options.get("approval_id"),
            )
        self.stdout.write(self.style.SUCCESS(
            definition.manifest.agent_id + " " + definition.manifest.version
            + " is now " + target.value
        ))
