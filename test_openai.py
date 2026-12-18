from openai import OpenAI
import os
from dotenv import load_dotenv

if __name__ == "__main__":
    # Manual check of the OpenAI key; run with `python test_openai.py`.
    # Guarded so Django's test discovery doesn't call the API on import.
    load_dotenv()

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "user", "content": "Hello"}
        ]
    )

    print(response.choices[0].message.content)