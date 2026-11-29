import asyncio

from livekit import rtc
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, JobProcess, cli, room_io
from livekit.plugins import gradium, openai, silero

from .settings import CALLBACK_METADATA, AgentSettings

GEMINI_COMPATIBILITY_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
AGENT_INSTRUCTIONS = (
    "You are an AI assistant speaking on a phone call. Answer in plain spoken language. "
    "Keep replies short and give the caller space to interrupt or ask a follow-up. "
    "Say when you are unsure and never invent a result."
)


def prewarm(process: JobProcess) -> None:
    process.userdata["vad"] = silero.VAD.load()


def create_server(settings: AgentSettings) -> AgentServer:
    server = AgentServer(
        host="127.0.0.1",
        port=0,
        num_idle_processes=1,
        ws_url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret.get_secret_value(),
    )
    server.setup_fnc = prewarm

    server.rtc_session(entrypoint, agent_name=settings.livekit_agent_name)
    return server


async def entrypoint(ctx: JobContext) -> None:
    settings = AgentSettings()
    await ctx.connect()
    async with asyncio.timeout(45):
        caller = await ctx.wait_for_participant(kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP)

    gradium_key = settings.gradium_api_key.get_secret_value()
    session = AgentSession(
        vad=ctx.proc.userdata["vad"],
        stt=gradium.STT(api_key=gradium_key, language=settings.gradium_language),
        llm=openai.LLM(
            model=settings.gemini_model,
            api_key=settings.google_api_key.get_secret_value(),
            base_url=GEMINI_COMPATIBILITY_URL,
        ),
        tts=gradium.TTS(
            api_key=gradium_key,
            **({"voice_id": settings.gradium_voice_id} if settings.gradium_voice_id else {}),
        ),
    )
    agent = Agent(instructions=AGENT_INSTRUCTIONS)
    await session.start(
        agent=agent,
        room=ctx.room,
        room_options=room_io.RoomOptions(participant_identity=caller.identity),
    )
    if ctx.job.metadata == CALLBACK_METADATA:
        opening = agent.chat_ctx.copy()
        opening.add_message(
            role="user",
            content="I requested an interactive callback. Start by sharing a random fact.",
        )
        session.generate_reply(
            chat_ctx=opening,
            instructions="Introduce yourself briefly, share one surprising, accurate fact, and invite a follow-up.",
            tool_choice="none",
        )


if __name__ == "__main__":
    cli.run_app(create_server(AgentSettings()))
