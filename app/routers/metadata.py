from typing import Annotated

from fastapi import APIRouter, Depends

from app.backends import StoreBackend, get_backend
from app.schemas import DatasetFreshness

router = APIRouter(prefix="/metadata", tags=["metadata"])


@router.get(
    "/freshness", response_model=DatasetFreshness, operation_id="get_dataset_freshness"
)
def get_dataset_freshness(
    backend: Annotated[StoreBackend, Depends(get_backend)],
) -> DatasetFreshness:
    """Where the retailer data comes from and when USDA last updated it."""
    return backend.dataset_freshness()
