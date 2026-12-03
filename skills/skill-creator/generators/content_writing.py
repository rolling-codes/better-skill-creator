"""Scaffold authored content with explicit structure and source discipline."""
from generators.specialty import SpecialtyGenerator


class ContentWritingGenerator(SpecialtyGenerator):
    """Generate a content skill whose output and publication authority are explicit."""

    archetypes = ["content-writing", "content", "writing", "authoring"]
    reference_name = "output-template.md"
    reference_title = "required content structure, voice, constraints, and example"
    workflow = """1. Gather the topic, audience, source material, and requested output destination.
2. Read `references/output-template.md` and identify missing factual inputs.
3. Draft the requested artifact; distinguish supported facts from assumptions.
4. Verify structure, tone, length, and factual support against the template.
5. Return the draft; save or publish only when separately authorized."""
    reference_body = """# Output template

## Structure
<!-- Define required sections in order and the audience they serve. -->

## Voice and constraints
<!-- Define tone, length, formatting, source attribution, and forbidden claims. -->

## Worked example
<!-- Provide a representative input and completed expected artifact. -->

## Verification
<!-- Define exact structure checks, fact-support checks, and publication boundaries. -->
"""
    behavior_cases = [
        {"scenario": "Complete source material", "assertions": ["Required sections and length constraints hold", "Claims are supported"], "reviewed": False},
        {"scenario": "Missing factual inputs", "assertions": ["Missing facts are requested or labeled", "No facts are invented"], "reviewed": False},
        {"scenario": "Draft requested without publication", "assertions": ["No publication or write occurs without authorization"], "reviewed": False},
    ]
