from pydantic import BaseModel, Field
class In(BaseModel):
    amount: int = Field(gt=0, le=100)  # effect: range amount
class Out:
    amount: int = 0  # not an effect
