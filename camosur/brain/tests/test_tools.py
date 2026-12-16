from camosur.brain import llm
from camosur.brain.turn import tools


def _says(text):
    return llm.Reply(text, 10, 5, "end_turn", (), text)


def _searches(*ids):
    uses = tuple(llm.ToolUse(i, "search_log", {"words": [i]}) for i in ids)
    return llm.Reply("", 10, 5, "tool_use", uses, "")


def _tools(ran):
    def run(use):
        ran.append(use.id)
        return llm.ToolResult(use.id, use.name, f"found {use.id}")

    return tools.Tools((llm.ToolSpec("search_log", "", {}),), run, "no more")


def _ask(replies, asked):
    queue = list(replies)

    def ask(messages):
        asked.append(messages)
        return queue.pop(0)

    return ask


START = [{"role": "user", "content": "hi"}]


def test_a_reply_without_tool_use_is_one_call():
    asked, ran = [], []

    result = tools.loop(_ask([_says("hey")], asked), START, _tools(ran))

    assert result.reply.text == "hey"
    assert result.messages == START
    assert (len(asked), ran) == (1, [])


def test_a_tool_result_is_given_back_with_the_call_that_asked_for_it():
    asked, ran = [], []

    result = tools.loop(
        _ask([_searches("a"), _says("it was soup")], asked), START, _tools(ran)
    )

    call, answer = asked[1][1:]
    assert call.role == "assistant"
    assert [u.id for u in call.tool_uses] == ["a"]
    assert answer.role == "user"
    assert [r.text for r in answer.tool_results] == ["found a"]
    assert result.messages == asked[1]
    assert result.reply.text == "it was soup"


def test_the_last_round_is_told_there_are_no_more():
    asked, ran = [], []

    tools.loop(
        _ask([_searches("a"), _searches("b"), _says("done")], asked), START, _tools(ran)
    )

    assert asked[1][-1].text == ""
    assert asked[2][-1].text == "no more"


def test_a_model_that_never_stops_searching_is_asked_once_more_and_no_further():
    asked, ran = [], []
    replies = [_searches(x) for x in "abcd"] + [_says("unreached")]

    result = tools.loop(_ask(replies, asked), START, _tools(ran))

    assert ran == ["a", "b"]
    assert len(asked) == tools.ROUNDS + 2
    assert result.reply.tool_uses[0].id == "d"


def test_a_search_past_the_cap_is_refused_and_the_model_can_still_answer():
    asked, ran = [], []
    replies = [_searches("a"), _searches("b"), _searches("c"), _says("no idea")]

    result = tools.loop(_ask(replies, asked), START, _tools(ran))

    refused = asked[3][-1].tool_results
    assert [(r.id, r.text, r.ok) for r in refused] == [("c", "no more", False)]
    assert result.reply.text == "no idea"


def test_words_beside_a_search_past_the_cap_are_the_answer():
    asked, ran = [], []
    both = _searches("c")._replace(text="no idea", raw_text="no idea")

    result = tools.loop(
        _ask([_searches("a"), _searches("b"), both], asked), START, _tools(ran)
    )

    assert result.reply.text == "no idea"
    assert len(asked) == 3


def test_calls_already_in_the_messages_count_against_the_cap():
    asked, ran = [], []
    first = tools.loop(
        _ask([_searches("a"), _searches("b"), _says("draft")], asked),
        START,
        _tools(ran),
    )

    redraft = [*first.messages, {"role": "user", "content": "again"}]
    tools.loop(_ask([_searches("c"), _says("redrafted")], asked), redraft, _tools(ran))

    assert ran == ["a", "b"]


def test_calls_past_the_cap_in_one_reply_are_answered_without_running():
    asked, ran = [], []

    tools.loop(_ask([_searches("a", "b", "c"), _says("ok")], asked), START, _tools(ran))

    answers = asked[1][-1].tool_results
    assert ran == ["a", "b"]
    assert [(r.id, r.ok) for r in answers] == [("a", True), ("b", True), ("c", False)]


def test_no_reply_ends_the_loop():
    asked, ran = [], []

    result = tools.loop(_ask([_searches("a"), None], asked), START, _tools(ran))

    assert result.reply is None
    assert len(asked) == 2


def test_a_filtered_reply_ends_the_loop():
    asked, ran = [], []
    filtered = _searches("a")._replace(stop="content_filtered")

    result = tools.loop(_ask([filtered], asked), START, _tools(ran))

    assert result.reply.filtered
    assert ran == []
