# Import a conversation

Open **More**, choose **Import history** and select a UTF-8 JSON file up to 8 MiB. Existing conversations stay in place. Keep a backup before importing. A minimal file looks like this.

```json
{
  "version": 1,
  "chats": [
    {
      "id": "example-01",
      "title": "Orion - review search filters",
      "provider": "codex",
      "messages": [
        {
          "text": "Which filters changed?",
          "reply": "The date filter now includes the end date.",
          "created_at": 1767225600000
        }
      ]
    }
  ]
}
```

Use a stable ID for each source conversation. The provider is `codex` or `claude`. Timestamps use Unix milliseconds. A missing reply is represented by JSON `null`. Include only text intended for the new conversation. Do not include API keys, access cookies or raw provider event files.

The desktop importer validates the complete file before writing. A file can contain up to 500 chats and 10,000 messages in total. See [the validator](import_history.py) for exact field and size rules. Keep imported content private until you have reviewed phone access. Future messages in an imported conversation may include previous messages as context for the selected provider.

The standalone `legacy_export.py`, `migrate_sessions.py` and `migrate_sidebar.py` utilities target older formats and are unnecessary for a new installation. They depend on the older tools or data being available. Read their help and work on a backup if you maintain one of those installations.
