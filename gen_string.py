import asyncio
from telethon import TelegramClient
from telethon.sessions import StringSession

async def generate_string_session():
    api_id = int(input("Enter API ID: "))
    api_hash = input("Enter API Hash: ")
    
    async with TelegramClient(StringSession(), api_id, api_hash) as client:
        print("Generated string session:")
        print(client.session.save())

if __name__ == "__main__":
    asyncio.run(generate_string_session())
