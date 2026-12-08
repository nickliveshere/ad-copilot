"""First test: send one question to Claude and print the answer.

Run it with:  python hello_claude.py
"""

# 1. Bring in the tools we need.
from dotenv import load_dotenv  # reads the .env file
import anthropic                # talks to Claude

# 2. Load the secret API key from .env (it never appears in this code).
load_dotenv()

# 3. Create a "client": our connection to Claude.
client = anthropic.Anthropic()

# 4. Send one question. Haiku is Claude's fastest, cheapest model.
response = client.messages.create(
    model="claude-haiku-5-5",
    max_tokens=300,  # upper limit on answer length (about 200 words)
    messages=[
        {
            "role": "user",
            "content": "In 3 short sentences, explain what an aviation "
                       "Airworthiness Directive is, for a beginner.",
        }
    ],
)

# 5. Print Claude's answer.
print(response.content[0].text)
