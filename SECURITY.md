# Security

camosur connects to the IRC servers you configure, sends prompts to the LLM provider you configure (local Ollama, Anthropic, OpenAI, or Amazon Bedrock), optionally fetches `https://` page titles for links in channel messages (`link_titles`), and stores conversation history, notes, and state in a local SQLite database. SASL passwords are read only from environment variables, never from configuration files.

## Reporting a vulnerability

Please use [GitHub's private vulnerability reporting](https://github.com/kjiwa/camosur/security/advisories/new) for this repository rather than opening a public issue.
