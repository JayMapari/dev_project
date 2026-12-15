"""Basic persistent ChromaDB document storage."""
from config.settings import get_settings


def _collection():
    import chromadb

    client = chromadb.PersistentClient(path=get_settings().chroma_db_path)
    return client.get_or_create_collection("research_documents")


def add_documents(ids: list[str], texts: list[str], metadatas: list[dict]) -> None:
    """Embed and upsert research text chunks with source metadata."""
    if not (len(ids) == len(texts) == len(metadatas)):
        raise ValueError("ids, texts, and metadatas must have equal lengths")
    from memory.embeddings import embed_texts

    if ids:
        _collection().upsert(ids=ids, documents=texts, metadatas=metadatas, embeddings=embed_texts(texts))


def search_documents(query: str, limit: int = 5) -> list[dict]:
    """Return nearest stored research chunks for a query."""
    from memory.embeddings import embed_texts

    result = _collection().query(query_embeddings=embed_texts([query]), n_results=max(1, min(limit, 20)))
    return [
        {"id": item_id, "text": text, "metadata": metadata}
        for item_id, text, metadata in zip(result["ids"][0], result["documents"][0], result["metadatas"][0])
    ]
