"""Infrastructure shared by the agents, independent of LangChain, LangGraph and the LLM provider.

    skill_loader.py    reads and validates local skills (<root>/<name>/SKILL.md, Agent Skills format)
    prompt_builder.py  joins a base prompt and the bodies of chosen skills into one system prompt

Plan: docs/E5_Orchestrated_Multi_Agent_System/E5_Agent_Skills_Implementation_Plan.md (phase 1).
"""
