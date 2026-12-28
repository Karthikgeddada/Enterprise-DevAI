import json

from config.llm_config import generate_response


async def reviewer_agent(code_files: list, changes: list | None = None) -> str:
    """Review generated code.

    On continue-runs, `changes` carries the unified diff against the base
    project so the review focuses on what changed this iteration instead of
    re-reviewing (and re-paying for) the whole project.
    """
    files_str = json.dumps(code_files, indent=2)
    changes_section = ""
    if changes:
        changes_section = (
            "\nThe diff below shows what CHANGED vs the existing project in "
            "this iteration. Focus your review on the changes (new and "
            "modified files); the rest of the project was reviewed in "
            "earlier iterations.\nChanges:\n"
            + json.dumps(changes, indent=2)[:8000]
            + "\n"
        )
    system_prompt = f"""You are the Reviewer Agent.
Review the provided code files for best practices, structure, naming conventions, and logic issues.{changes_section}
List the potential issues or suggestions for improvement. If the code is good, say "LGTM".

Code Files: {files_str}
"""
    return await generate_response(system_prompt)
