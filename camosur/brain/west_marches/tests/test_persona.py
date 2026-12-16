def test_persona_paused_lines_are_sentence_case_without_exclamations(persona):
    assert persona.activity_lines("west_marches", "paused")
    for line in persona.activity_lines("west_marches", "paused"):
        assert line[0].isupper()
        assert "!" not in line
