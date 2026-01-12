import faiss
import numpy as np
import pickle
import os
import logging
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)

class VectorStore:
    def __init__(self, index_path="faiss_db/index.bin", store_path="faiss_db/store.pkl"):
        self.index_path = index_path
        self.store_path = store_path
        self.dimension = 768  # Gemini embedding dimension
        self.index = None
        self.doc_store = {} # int_id -> { "id": str, "text": str, "metadata": dict }
        self.id_map = {}    # str_id -> int_id
        self.next_id = 0
        
        # Ensure directory exists
        os.makedirs(os.path.dirname(self.index_path), exist_ok=True)

        self._load()

    def _load(self):
        """Loads the FAISS index and document store from disk."""
        if os.path.exists(self.index_path) and os.path.exists(self.store_path):
            try:
                self.index = faiss.read_index(self.index_path)
                with open(self.store_path, "rb") as f:
                    data = pickle.load(f)
                    self.doc_store = data.get("doc_store", {})
                    self.id_map = data.get("id_map", {})
                    self.next_id = data.get("next_id", 0)
                logger.info("Loaded FAISS index and doc store.")
            except Exception as e:
                logger.error(f"Error loading FAISS index: {e}")
                self._create_new_index()
        else:
            self._create_new_index()

    def _create_new_index(self):
        """Creates a new FAISS index."""
        # Using IndexFlatL2 for exact search. Wrapped in IndexIDMap to support custom IDs.
        self.index = faiss.IndexIDMap(faiss.IndexFlatL2(self.dimension))
        self.doc_store = {}
        self.id_map = {}
        self.next_id = 0
        logger.info("Created new FAISS index.")

    def _save(self):
        """Saves the FAISS index and document store to disk."""
        try:
            faiss.write_index(self.index, self.index_path)
            with open(self.store_path, "wb") as f:
                pickle.dump({
                    "doc_store": self.doc_store,
                    "id_map": self.id_map,
                    "next_id": self.next_id
                }, f)
            logger.info("Saved FAISS index and doc store.")
        except Exception as e:
            logger.error(f"Error saving FAISS index: {e}")

    def add_documents(self, documents: List[str], metadatas: List[Dict[str, Any]], ids: List[str], embeddings: List[List[float]]):
        """
        Adds documents with pre-computed embeddings to the FAISS index.
        """
        if not documents:
            return

        try:
            # Prepare data
            vectors = np.array(embeddings).astype('float32')
            faiss_ids = []
            
            for i, doc_id in enumerate(ids):
                if doc_id in self.id_map:
                    # If ID exists, we reuse the internal ID (update)
                    int_id = self.id_map[doc_id]
                    # Remove old vector from index before adding new one?
                    # FAISS IndexIDMap doesn't support update easily, so we remove and add.
                    self.index.remove_ids(np.array([int_id]))
                else:
                    int_id = self.next_id
                    self.next_id += 1
                    self.id_map[doc_id] = int_id
                
                faiss_ids.append(int_id)
                self.doc_store[int_id] = {
                    "id": doc_id,
                    "text": documents[i],
                    "metadata": metadatas[i]
                }

            # Add to FAISS
            self.index.add_with_ids(vectors, np.array(faiss_ids))
            
            # Save persistence
            self._save()
            logger.info(f"Added {len(documents)} docs to FAISS")
            
        except Exception as e:
            logger.error(f"Error adding documents to FAISS: {e}")
            raise e

    def query(self, query_text: str, query_embedding: List[float], n_results: int = 5, where: Dict = None) -> Dict:
        """
        Queries the FAISS index using the query embedding.
        Returns format similar to ChromaDB for compatibility:
        {
            "ids": [[id1, id2...]],
            "documents": [[doc1, doc2...]],
            "metadatas": [[meta1, meta2...]],
            "distances": [[dist1, dist2...]]
        }
        """
        try:
            vector = np.array([query_embedding]).astype('float32')
            distances, indices = self.index.search(vector, n_results)
            
            result_ids = []
            result_docs = []
            result_metas = []
            result_dists = []

            # Process results (indices[0] is the list of neighbors for the first query vector)
            for i, int_id in enumerate(indices[0]):
                if int_id == -1: continue # No result found
                
                doc_data = self.doc_store.get(int_id)
                if not doc_data: continue

                # Apply metadata filtering if 'where' is provided
                if where:
                    match = True
                    for key, value in where.items():
                        if doc_data["metadata"].get(key) != value:
                            match = False
                            break
                    if not match:
                        continue

                result_ids.append(doc_data["id"])
                result_docs.append(doc_data["text"])
                result_metas.append(doc_data["metadata"])
                result_dists.append(float(distances[0][i]))

            return {
                "ids": [result_ids],
                "documents": [result_docs],
                "metadatas": [result_metas],
                "distances": [result_dists]
            }

        except Exception as e:
            logger.error(f"Error querying FAISS: {e}")
            return {"ids": [], "documents": [], "metadatas": [], "distances": []}

    def delete_file_chunks(self, file_id: str):
        """
        Deletes all chunks associated with a specific file_id.
        """
        try:
            ids_to_remove = []
            int_ids_to_remove = []

            # Find IDs to remove
            for int_id, data in self.doc_store.items():
                if data["metadata"].get("file_id") == file_id:
                    ids_to_remove.append(data["id"])
                    int_ids_to_remove.append(int_id)

            if not int_ids_to_remove:
                logger.info(f"No chunks found for file {file_id}")
                return

            # Remove from FAISS
            self.index.remove_ids(np.array(int_ids_to_remove))

            # Remove from store
            for int_id in int_ids_to_remove:
                del self.doc_store[int_id]
            
            for doc_id in ids_to_remove:
                del self.id_map[doc_id]

            self._save()
            logger.info(f"Deleted {len(int_ids_to_remove)} chunks for file {file_id}")

        except Exception as e:
            logger.error(f"Error deleting chunks for file {file_id}: {e}")

    def get(self, ids: List[str]):
        """
        Check if documents exist in the store.
        Returns {"ids": [found_ids]}
        """
        found_ids = []
        for doc_id in ids:
            if doc_id in self.id_map:
                found_ids.append(doc_id)
        return {"ids": found_ids}
