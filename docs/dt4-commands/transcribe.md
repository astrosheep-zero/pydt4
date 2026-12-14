# transcribe (DT4)

```python
transcribe(*, record: Record, language: str | None = None,
           timestamps: bool | None = None) -> str | None
```

Opt-in live usage (may run a configured transcription/model service):

```python
from pydt4 import DEVONthink
app = DEVONthink(terminology='dt4')
# Requires a selected supported audio/video, PDF or image record.
record = app.selected_records[0]
text = app.transcribe(record=record, language='en', timestamps=False)
```

Required keyword-only `record` is a content record: audio, video with an audio
track, PDF or image. There is no direct argument. Event `DTpa/cda5` sends named
`record` as `DTrc`, `language` as `lang`, and `timestamps` as `tist`.

Returns transcribed text (including an empty string) or `None` for a missing
result. An omitted language/timestamps option uses application settings;
`language=''` requests automatic detection, while `timestamps=False` explicitly
turns timestamps off. `None` omits those options, not the required record.

DT4 only; DT3 raises `UnsupportedFeatureError` before sending. Live transcription
requires supported content, an eligible installed edition and available configured
engines/models; settings may entail network access or paid service use. This API
returns text and does not itself import a new record. Native-descriptor tests do
not transcribe actual content, call providers or establish live/edition success.
