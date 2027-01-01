"""Command line: python ask.py "Is the CKD stage for MBR-1001 supported?" """
import argparse

from dotenv import load_dotenv

from app.corpus import load_corpus
from app.llm import provider_from_env
from app.pipeline import Service
from app.retrieval import Retriever

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--prompt", choices=["v1", "v2", "v3"], default="v3")
    a = ap.parse_args()
    load_dotenv()
    service = Service(Retriever(load_corpus("corpus")[1]), provider_from_env())
    print(service.ask(a.question, a.prompt).model_dump_json(indent=2))
