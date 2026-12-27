from pathlib import Path

import pytest

from mooha.agent import Agent, AgentConfig, load_config


class FakeModel:
    def __init__(self):
        self.calls = []

    def chat(self, messages):
        self.calls.append(list(messages))
        return f"svar {len(self.calls)}"


class BrokenModel:
    def chat(self, messages):
        raise RuntimeError("trasig")


CONFIG = AgentConfig(name="test", model="fake", system_prompt="Hej", tools=[])


def test_agent_remembers_conversation():
    model = FakeModel()
    agent = Agent(CONFIG, model)

    assert agent.run("fråga 1") == "svar 1"
    assert agent.run("fråga 2") == "svar 2"

    roles = [m["role"] for m in agent.messages]
    assert roles == ["system", "user", "assistant", "user", "assistant"]
    assert len(model.calls[1]) == 4  # modellen såg hela samtalet


def test_failed_call_leaves_conversation_unchanged():
    agent = Agent(CONFIG, BrokenModel())
    with pytest.raises(RuntimeError):
        agent.run("fråga")
    assert len(agent.messages) == 1


def test_all_agent_files_load():
    paths = list((Path(__file__).parent.parent / "agents").glob("*.toml"))
    assert paths
    for path in paths:
        assert load_config(path).system_prompt
