import os
from dotenv import load_dotenv

load_dotenv()


class Settings:
    # Agency identity
    AGENCY_NAME: str = os.getenv("AGENCY_NAME", "Emergency Management Office AI")

    # LLM & Modes
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
    NARAROUTER_API_KEY: str = os.getenv("NARAROUTER_API_KEY", "")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "mimo-v2.5-pro-free")
    DRY_RUN: bool = os.getenv("DRY_RUN", "True").lower() == "true"

    # Search & External APIs
    TAVILY_API_KEY: str = os.getenv("TAVILY_API_KEY", "")
    PEOPLESENSE_API_KEY: str = os.getenv("PEOPLESENSE_API_KEY", "")
    PEOPLESENSE_API_URL: str = os.getenv(
        "PEOPLESENSE_API_URL",
        "https://api.peoplesense.city/place-occupancy?place_id=ALL"
    )
    HEYGEN_API_KEY: str = os.getenv("HEYGEN_API_KEY", "")
    PUBLISHING_WEBHOOK_URL: str = os.getenv("PUBLISHING_WEBHOOK_URL", "")

    # Server
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", 8092))
    DEBUG: bool = os.getenv("DEBUG", "True").lower() == "true"
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")

    # Output root — individual events write to output/{timestamp}/
    OUTPUT_DIR: str = os.getenv("OUTPUT_DIR", "./output")

    # AWS & DynamoDB
    AWS_ACCESS_KEY_ID: str = os.getenv("AWS_ACCESS_KEY_ID", "")
    AWS_SECRET_ACCESS_KEY: str = os.getenv("AWS_SECRET_ACCESS_KEY", "")
    AWS_DEFAULT_REGION: str = os.getenv("AWS_DEFAULT_REGION", "us-west-2")
    DYNAMODB_TABLE_NAME: str = os.getenv("DYNAMODB_TABLE_NAME", "ShakeAlert_MQTT_Capture")

    def get_llm(self, temperature: float = 0.2):
        """
        Return the appropriate Chat model instance based on settings.
        Supports direct Gemini API, OpenRouter, and NaraRouter.
        """
        if self.DRY_RUN:
            return None
            
        if self.NARAROUTER_API_KEY:
            from langchain_openai import ChatOpenAI
            return ChatOpenAI(
                openai_api_base="https://router.bynara.id/v1",
                openai_api_key=self.NARAROUTER_API_KEY,
                model_name=self.LLM_MODEL,
                temperature=temperature,
            )
        elif self.OPENROUTER_API_KEY:
            from langchain_openai import ChatOpenAI
            return ChatOpenAI(
                openai_api_base="https://openrouter.ai/api/v1",
                openai_api_key=self.OPENROUTER_API_KEY,
                model_name=self.LLM_MODEL,
                temperature=temperature,
            )
        else:
            from langchain_google_genai import ChatGoogleGenerativeAI
            return ChatGoogleGenerativeAI(
                model="gemini-2.5-flash",
                temperature=temperature,
                google_api_key=self.GEMINI_API_KEY,
            )

    @classmethod
    def validate(cls):
        if not cls.DRY_RUN:
            if not cls.GEMINI_API_KEY and not cls.OPENROUTER_API_KEY and not cls.NARAROUTER_API_KEY:
                raise ValueError("Either GEMINI_API_KEY, OPENROUTER_API_KEY, or NARAROUTER_API_KEY is required when DRY_RUN is False")
            if not cls.TAVILY_API_KEY:
                raise ValueError("TAVILY_API_KEY is required when DRY_RUN is False")
        return True


settings = Settings()

