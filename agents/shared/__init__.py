"""Infrastructure shared by the agents, independent of LangGraph and of the agents' own logic.

    llm_config.py      the NVIDIA NIM endpoint, model and key (read from the .env); no network, no model call
    llm_client.py      the HTTP client of the Triage, Diagnosis and Reporting agents (the Research agent uses ChatNVIDIA)
    skill_loader.py    reads and validates local skills (<root>/<name>/SKILL.md, Agent Skills format)
    prompt_builder.py  joins a base prompt and the bodies of chosen skills into one system prompt
    redaction.py       removes known secrets from a text before it is shown, logged or stored
    offline_guard.py   test tool: runs a suite with every connection outside this machine blocked

Skills plan: docs/E5_Orchestrated_Multi_Agent_System/experiments/E5_Agent_Skills_Implementation_Plan.md (phase 1).
"""
