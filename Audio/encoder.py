import os
import json
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from google.genai import types

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"
load_dotenv(dotenv_path=ENV_PATH)


class Encoder:
    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise EnvironmentError(
                f"GEMINI_API_KEY not found. Check: {ENV_PATH}"
            )
        self.client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=30000)
        )
        self.model_id = "gemini-3.5-flash-lite"

    def encode(self, transcript, previous_context=None):
        if not isinstance(transcript, str) or not transcript.strip():
            raise ValueError("Transcript cannot be empty.")
        if previous_context is None:
            previous_context = {}
        required_fields = [
            "activity_type",
            "city",
            "date",
            "duration_minutes",
            "earliest_start",
            "latest_start"
        ]
        if "data" in previous_context:
            previous_data = previous_context["data"]
        else:
            previous_data = previous_context
        prompt = f"""
            You are an information extraction assistant for an
            outdoor activity planning application.

            Your task is to extract activity requirements and maintain
            conversation context.

            PREVIOUS CONTEXT:
            {json.dumps(previous_data, indent=4)}

            NEW USER TRANSCRIPT:
            {transcript}

            Return ONLY valid JSON matching this structure:

            {{
                "status": "ready or needs_clarification",
                "activity_type": null,
                "city": null,
                "date": null,
                "duration_minutes": null,
                "earliest_start": null,
                "latest_start": null,
                "ground_names": [],
                "timezone": null,
                "missing_fields": [],
                "follow_up_questions": [],
                "transcript": ""
            }}

            RULES:

            1. Never invent information.
            2. Use null for unavailable values.
            3. Use an empty array if no ground names are mentioned.
            4. Date format must be YYYY-MM-DD.
            5. Time format must be 24-hour HH:MM.
            6. Required fields are:
            activity_type, city, date, duration_minutes,
            earliest_start, latest_start.
            7. Use previous context to preserve known information.
            8. Update a field if the new transcript provides a new value.
            9. If the user corrects an earlier value, use the corrected value.
            10. Do not erase previously known values unless the user
                explicitly changes or removes them.
            11. Do not treat a clarification answer as a new activity request.
            12. Recalculate missing_fields after merging previous context
                with the new transcript.
            13. Set status to needs_clarification if any required field
                is missing. Otherwise set it to ready.
            14. Generate a natural, clear follow-up question for every
                missing required field.
            15. Return all follow-up questions together in a JSON array
                of strings.
            16. Do not generate questions for fields that already have values.
            17. If no required fields are missing, return an empty array.
            18. Preserve the new user transcript in the transcript field.
            19. Resolve relative dates only when the current date and
                relevant timezone are available. Otherwise use null.
            20. earliest_start and latest_start refer to the permitted
                activity start-time window.
            21. Do not return follow-up questions as a single string.
            22. Return every key in the specified JSON structure.

        """
        print("Sending transcript to Gemini...", flush=True)
        response = self.client.models.generate_content(
            model=self.model_id,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0,
                response_mime_type="application/json"
            )
        )
        if not response.text:
            raise ValueError("Gemini returned an empty response.")
        try:
            result = json.loads(response.text)
        except json.JSONDecodeError as e:
            raise ValueError(
                f"Gemini returned invalid JSON: {response.text}"
            ) from e
        if not isinstance(result, dict):
            raise ValueError("Gemini response must be a JSON object.")
        output_keys = {
            "status",
            "activity_type",
            "city",
            "date",
            "duration_minutes",
            "earliest_start",
            "latest_start",
            "ground_names",
            "timezone",
            "missing_fields",
            "follow_up_questions",
            "transcript"
        }
        missing_keys = output_keys - result.keys()
        if missing_keys:
            raise ValueError(
                f"Gemini response is missing keys: {missing_keys}"
            )
        missing_fields = [
            field for field in required_fields
            if result.get(field) is None or result.get(field) == ""
        ]
        result["missing_fields"] = missing_fields
        all_fields_present = len(missing_fields) == 0
        if not isinstance(result["follow_up_questions"], list):
            raise ValueError(
                "follow_up_questions must be a JSON array."
            )
        if not all(
            isinstance(question, str)
            for question in result["follow_up_questions"]
        ):
            raise ValueError(
                "Every follow-up question must be a string."
            )
        if all_fields_present:
            result["status"] = "ready"
            result["follow_up_questions"] = []
        else:
            result["status"] = "needs_clarification"
        return {
            "all_fields_present": all_fields_present,
            "data": result
        }
