"""A bounded tool loop for one reply: a few rounds of tool calls, then a last call."""

from collections.abc import Callable, Sequence
from typing import NamedTuple

from camosur.brain import llm

ROUNDS = 2

Ask = Callable[[list], llm.Reply | None]


class Tools(NamedTuple):
    """The tools a reply may call, what runs a call, and what the model is told once
    its calls are used up."""

    specs: tuple[llm.ToolSpec, ...]
    run: Callable[[llm.ToolUse], llm.ToolResult]
    last_call: str


class Asked(NamedTuple):
    """The last reply, None when no call could be made, and the messages that drew it."""

    reply: llm.Reply | None
    messages: list


def loop(ask: Ask, messages: Sequence[llm.Turn | dict], tools: Tools) -> Asked:
    """Asks until the model answers. At most `ROUNDS` tool calls are run, counting those
    already in `messages`, so a redraft has what its first draft left. A reply past that
    which only calls a tool is refused and asked for once more."""
    messages = list(messages)
    used = sum(len(m.tool_results) for m in messages if isinstance(m, llm.Turn))
    refused = False
    while True:
        reply = ask(messages)
        if reply is None or reply.filtered or not reply.tool_uses:
            return Asked(reply, messages)
        if used >= ROUNDS:
            if refused or reply.text.strip():
                return Asked(reply, messages)
            refused = True
        answers = tuple(
            tools.run(use)
            if used + i < ROUNDS
            else llm.ToolResult(use.id, use.name, tools.last_call, False)
            for i, use in enumerate(reply.tool_uses)
        )
        used += len(answers)
        messages = [
            *messages,
            llm.Turn("assistant", reply.raw_text, reply.tool_uses),
            llm.Turn(
                "user", tools.last_call if used >= ROUNDS else "", tool_results=answers
            ),
        ]
