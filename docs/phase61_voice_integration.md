# ClearSlot Phase 6.1

## Local setup

Use the existing browser-authenticated `clear-air-window` AWS profile for Nova Lite. Install the optional speech dependencies and download pinned public model weights once. Inference reuses a local model and does not download weights at runtime.

```powershell
.venv/Scripts/python.exe -m pip install -r requirements-voice.txt
.venv/Scripts/python.exe -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-small',revision='536b0662742c02347bc0e980a01041f333bce120',local_dir='build/phase61-whisper-small',allow_patterns=['model.bin','config.json','tokenizer.json','vocabulary.*'])"
$env:AWS_PROFILE = 'clear-air-window'
$env:CLEARSLOT_WHISPER_MODEL_DIR = (Resolve-Path build/phase61-whisper-small).Path
.venv/Scripts/python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

Run `npm run dev` from `frontend/`. The conversational panel talks to the local FastAPI backend on port 8000. The configured frontend mode determines where confirmed recommendation requests go. To submit them to AWS and use the existing Amazon Location services, set the public API URL as described in the [frontend setup](../frontend/README.md).

1. Open **Plan by voice or text**. Send “I want to play cricket in Delhi today.”
2. Answer the clarification with a duration and a future IST time window. For a voice reply, record, stop, review the editable transcript and send it.
3. Edit the summary or send a correction such as “Actually, make it football.” Check that the other fields remain.
4. Search using the existing location picker, select the matches, and press **Confirm and compare**.
5. Review the existing results, monitoring evidence and explanation. Try Dhanbad or Bengaluru for a regional example.

## API contracts

The local API publishes both contracts at `/docs` and `/openapi.json`. The existing AWS Gateway private route uses `AWS_IAM`. The guest allowlist excludes the conversational endpoints.

| Route | Request | Result |
| --- | --- | --- |
| `POST /api/v1/intent/parse` | JSON containing `text`, optional `previous_context` and `selected_city`. The timezone defaults to `Asia/Kolkata`. Structured edits can send `edited_context` in place of `text`. | `all_fields_present`, validated `data` and round-trip `context`. Includes missing fields, deterministic questions and timezone-aware timestamps. |
| `POST /api/v1/voice/transcribe` | Raw `application/octet-stream`, up to 1 MB and 30 seconds. Supports WAV, MP3, WebM, MP4 and Ogg by actual media type. | Transcript, detected language, duration, status, provider, model and latency. |

An activity between 14:00 and 18:00 with a two-hour duration has a latest start of 16:00. An activity starting between 14:00 and 18:00 can finish at 20:00. The original time bound remains when the duration changes.

## Verification and hosted release

The hosted planner uses the browser Web Speech API and supports typed input in every browser. Use **Use microphone**, review or edit the transcript, and press **Send message**. Both inputs use the public intent endpoint. ClearSlot receives text only in the hosted speech flow. The browser vendor may process microphone audio. Local development keeps the Faster Whisper recording and upload flow.

The guest intent route is `POST /public/api/v1/intent/parse`. It requires the existing anonymous browser session header, accepts only the bounded planning schema, and uses the API Gateway source address for an atomic DynamoDB budget. Limits are ten requests per minute per IPv4 address or IPv6 /64, twenty per minute globally, and 250 per UTC day globally. Counters expire. The guest route cannot invoke the transcription worker or prompt Bedrock outside the intent extractor.

The [Nova Lite evaluation](../reports/phase61_intent_evaluation.json) passed ten labelled synthetic cases, with 481 ms median latency and a 2.32 s maximum. The supplied fixture is MP3 in a `.wav` file. Faster Whisper Small CPU INT8 transcribed it as “Hello, what's up?” This fixture does not establish Hindi or mixed Hindi-English accuracy.

The hosted planner uses the same guest access as the manual planner. The existing private intent endpoint remains available to signed callers.

Whisper runs in a dedicated Sydney Lambda with a 3,008 MiB memory budget. The API invokes it synchronously and keeps the frozen forecast stack separate. In a local Linux container, Whisper Small used 911 MiB peak resident memory, spent 8.05 s initializing and handled the sample codecs in 6.82–10.96 s warm. Its initial deployed call hit the worker’s 23-second timeout. The release switched to multilingual Faster Whisper Base, pinned to revision `ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66`, with two CPU threads and greedy decoding. Both the supplied sample and the synthesized Bengaluru request transcribed correctly in a local smoke. The local configuration can still use Small. No queue or audio bucket is needed. At 1,000 monthly calls averaging 15 seconds, budget about US$1–2/month before credits for the worker and image, plus API and Nova calls. [Lambda pricing](https://aws.amazon.com/lambda/pricing/) · [ECR pricing](https://aws.amazon.com/ecr/pricing/) · [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/).

Rollback would restore the prior API image digest and Amplify release and revert the worker and scoped Cognito changes through CloudFormation. The frozen PM2.5 artifact, forecasting jobs and DynamoDB data require no migration.
