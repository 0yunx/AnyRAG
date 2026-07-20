"""Conservative cleaner behavior and raw-source traceability."""

from backend.preprocess.markdown_cleaner import clean_markdown


def test_invisible_noise_and_blank_runs_are_cleaned_with_raw_mapping() -> None:
    source = "\ufeffHello\u200b world\n\n\n\nNext\n"
    cleaned = clean_markdown(source)
    assert cleaned.text == "Hello world\n\n\nNext\n"
    assert cleaned.source_span(0, len(cleaned.text)) == (0, len(source))
    assert len(cleaned.source_boundaries) == len(cleaned.text) + 1


def test_third_adjacent_prose_duplicate_collapses_to_one() -> None:
    source = "Repeated paragraph.\n\nRepeated paragraph.\n\nRepeated paragraph.\n\nTail.\n"
    cleaned = clean_markdown(source)
    assert cleaned.text.count("Repeated paragraph.") == 1
    assert cleaned.text.endswith("Tail.\n")
    assert cleaned.source_boundaries[-1] == len(source)


def test_two_adjacent_prose_duplicates_are_preserved() -> None:
    source = "Keep me.\n\nKeep me.\n"
    assert clean_markdown(source).text.count("Keep me.") == 2


def test_code_table_list_and_markdown_structure_are_not_deduplicated() -> None:
    source = (
        "```text\nsecret\u200b\nsecret\u200b\nsecret\u200b\n```\n"
        "| a | b |\n|---|---|\n| a | b |\n| a | b |\n"
        "- item\n- item\n- item\n"
    )
    cleaned = clean_markdown(source)
    assert cleaned.text == source


def test_multiline_html_block_is_not_deduplicated() -> None:
    source = "<div>\nRepeated paragraph.\n\nRepeated paragraph.\n\nRepeated paragraph.\n</div>\n"

    assert clean_markdown(source).text == source
