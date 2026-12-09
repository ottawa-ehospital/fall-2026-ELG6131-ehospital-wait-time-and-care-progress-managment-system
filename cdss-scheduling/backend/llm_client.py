# llm_client.py

import os
import json
from openai import OpenAI, OpenAIError
from dotenv import load_dotenv
load_dotenv()


# OpenAI setup
client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))

# Model used by both calls below. The original gpt-4-1106-preview has been
# retired by OpenAI and now returns 404 model_not_found. Change this one
# constant to switch models (gpt-4o-mini is the cheaper option).
MODEL = "gpt-4o"

def call_llm_json(system_prompt: str, messages: list[dict]) -> dict:
    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                *messages
            ],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "extract_intent",
                        "description": "Extracts structured user intent and arguments.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string"},
                                "arguments": {
                                    "type": "object",
                                    "properties": {
                                        "slot_index": {"type": "integer"},
                                        "description": {"type": "string"},
                                        "preferred_date": {"type": "string"},
                                        "preferred_time": {"type": "string"},
                                        "target": {"type": "string"},
                                        "target_date": {"type": "string"},
                                        "target_time": {"type": "string"},
                                        "from_date": {"type": "string"},
                                        "to_date": {"type": "string"},
                                        "start_date": {"type": "string"},
                                        "days_ahead": {"type": "integer"},
                                        "slot_time": {"type": "string"},
                                        "type": {"type": "string"},  # for general_chat
                                        "time_pref": {"type": "string"},
                                        "specialty": {"type": "string"},
                                        "body_area": {"type": "string"},
                                        "urgent": {"type": "boolean"},
                                        "list_days": {"type": "boolean"},
                                        "patient_name": {"type": "string"},
                                        "weekdays": {"type": "string"},
                                        "start_time": {"type": "string"},
                                        "end_time": {"type": "string"},
                                        "weeks": {"type": "integer"},
                                        "feedback": {"type": "string"},
                                        "topic": {"type": "string"},
                                        "questions": {"type": "array", "items": {"type": "string"}}
                                    },
                                    "required": [] 
                                }
                            },
                            "required": ["action", "arguments"]
                        }
                    }
                }
            ],
            tool_choice={"type": "function", "function": {"name": "extract_intent"}},
            temperature=0
        )

        tool_calls = response.choices[0].message.tool_calls
        if tool_calls:
            args_json_str = tool_calls[0].function.arguments
            return json.loads(args_json_str)

        print("[WARN] No tool_calls returned")
        return {}
    except (OpenAIError, json.JSONDecodeError) as e:
        print("[LLM ERROR] call_llm_json failed:", e)
        return {}



def call_llm(system_prompt: str, messages: list[dict]) -> str:

    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                *messages
            ],
            temperature=0.5
        )
        return response.choices[0].message.content or ""
    except OpenAIError as e:
        print("[LLM ERROR] call_llm failed:", e)
        return ""


def call_llm_object(system_prompt: str, text: str) -> dict | None:
    """
    One JSON object from the model, or None if the call or parsing failed.
    None is distinct from {} so callers can tell "the model said no" from
    "we don't know": feedback triage treats a failure as "needs review".
    """
    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": text}],
            response_format={"type": "json_object"},
            temperature=0,
        )
        data = json.loads(response.choices[0].message.content or "")
        return data if isinstance(data, dict) else None
    except (OpenAIError, json.JSONDecodeError) as e:
        print("[LLM ERROR] call_llm_object failed:", type(e).__name__)
        return None
