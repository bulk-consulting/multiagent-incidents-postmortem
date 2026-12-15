"""The tools the triage agent can use.

A tool has two parts:
  1. a normal Python function (does the real work),
  2. a description (TOOLS) that the model reads to know what the tool is for
     and which arguments it accepts.
"""
import json
from pathlib import Path
from typing import Optional

DATA_FILE = Path(__file__).parent / "data" / "investigations.json"


def list_investigations(service: Optional[str] = None, incidents: Optional[list] = None) -> dict:
    """The tool: return the recent investigations, of one service if `service` is given.

    `incidents` is the list of saved incidents. The API reads it from the database and gives it to the agent
    (see run_agent). Without it, the 4 example investigations of the JSON file are used (tests and demos of the agent).
    The model never sees this argument: run_tool fills it in.
    """
    # The answer always starts with "service_filter" (None when no service was asked), then the optional "note",
    # then "investigations": this is the text the model reads in the tool result, and it is kept as it was before
    # the simplification of 2026-12-03 (the key order is part of that text).
    service_filter = service or None

    # 1. If the model asked for a service, search only that one.
    found = []
    if service:
        found = search_incidents(service, incidents)

    # 2. Something found: return it.
    if found:
        return {"service_filter": service_filter, "investigations": found}

    # 3. Nothing found, or no service asked: search without the filter. The model may have guessed
    #    the service name wrong, and that must not hide the investigation we are looking for.
    all_incidents = search_incidents(None, incidents)
    result = {"service_filter": service_filter}
    if service:
        result["note"] = "No investigation has this service, so all investigations are shown."
    result["investigations"] = all_incidents
    return result


def search_incidents(service: Optional[str] = None, incidents: Optional[list] = None) -> list[dict]:
    """The saved incidents. With `service`, only the ones that match.

    `incidents` is the list the API read from the database. Without it (None), the example incidents of the JSON
    file are used. An empty list is different from None: it means "there are no saved incidents".
    """
    # 1. The incidents we search in: the ones we were given, or the ones of the JSON file.
    if incidents is not None:
        all_incidents = incidents
    else:
        file_text = DATA_FILE.read_text(encoding="utf-8")
        all_incidents = json.loads(file_text)

    # 2. No filter: return all of them.
    if not service:
        return all_incidents

    # 3. Filter incidents with a similar service name
    asked_service = service.strip().lower()
    matches = []
    for incident in all_incidents:
        saved_service = incident["service"].lower()
        names_match = saved_service in asked_service or asked_service in saved_service
        if names_match:
            matches.append(incident)
    return matches


# Tool name -> Python function.
TOOL_FUNCTIONS = {
    "list_investigations": list_investigations,
}

# What the model sees. The description tells it WHEN to use the tool.
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_investigations",
            "description": (
                "List the recent incident investigations (incident_id, summary, service, status). "
                "Use it to check whether the problem the analyst reports is already "
                "being investigated."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "service": {
                        "type": "string",
                        "description": "Affected service, to see only its investigations (example: checkout).",
                    },
                },
                "required": [],
            },
        },
    },
]


def clean_tool_name(name: str) -> str:
    """Some models glue extra text to the tool name (GPT-OSS did it: 'list_investigationscommentary').
    If the name starts with a known tool name, use the known name. It protects the agent if the model changes."""
    for known in TOOL_FUNCTIONS:
        if name.startswith(known):
            return known
    return name


def run_tool(name: str, arguments_json: str, incidents: Optional[list] = None) -> dict:  # the result, or {"error": ...}
    """Run the tool the model asked for and return its result.

    `incidents` are the saved incidents of the API (None = the example file). They come from the code and are not
    an argument of the model.

    If something goes wrong, return {"error": ...}. That error goes back to the model,
    which can read it and try again.
    """
    function = TOOL_FUNCTIONS.get(name)
    if function is None:
        return {"error": f"Unknown tool: {name}"}
    try:
        # The arguments come as JSON text, for example '{"service": "checkout"}'. Without arguments, "{}".
        arguments = json.loads(arguments_json or "{}")
        # The saved incidents are always the ones of the code, even if the model wrote an "incidents" argument.
        arguments["incidents"] = incidents
        # The ** turns the dict into named arguments:
        # {"service": "checkout"} becomes list_investigations(service="checkout", incidents=...).
        return function(**arguments)
    except Exception as error:
        return {"error": str(error)}
