"""One Sol image call selects both category levels; no reviewer or repair call."""
import base64
import mimetypes
from functools import lru_cache
from pathlib import Path
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, create_model, model_validator

from agents.categories import CATEGORIES
from agents.joint_prompt import JOINT_PROMPT

MODEL = "gpt-6-sol"


class TestJoint(BaseModel):
    # Match the evaluation output fields and enum order.
    category: Literal[tuple(CATEGORIES)] = Field(...)
    sub_category: Literal[tuple(dict.fromkeys(s for ss in CATEGORIES.values() for s in ss))] = Field(...)
    reason: str = Field(...)

    @model_validator(mode="after")
    def valid_pair(self):
        if self.sub_category not in CATEGORIES[self.category]:
            raise ValueError("대분류에 속하지 않는 소분류입니다.")
        return self


def photo_content(path):
    photo = Path(path)
    encoded = base64.b64encode(photo.read_bytes()).decode("ascii")
    mime = mimetypes.guess_type(photo.name)[0] or "image/jpeg"
    return [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}]


class JointClassifier:
    def __init__(self, model):
        self.model = model
        self.chains = {}

    def classify(self, photo_path, *, selected_category="", selected_sub_category=""):
        if selected_category and selected_category not in CATEGORIES:
            raise ValueError("허용되지 않은 대분류입니다.")
        if selected_sub_category and selected_sub_category not in CATEGORIES.get(selected_category, []):
            raise ValueError("허용되지 않은 대소분류 조합입니다.")
        if selected_category and selected_sub_category:
            return TestJoint(category=selected_category, sub_category=selected_sub_category,
                             reason="담당자가 선택한 분류"), "user"
        if not photo_path:
            raise ValueError("사진이 없으면 담당자가 대분류와 소분류를 모두 선택해야 합니다.")
        key = selected_category or ""
        if key not in self.chains:
            schema = TestJoint
            if selected_category:
                # Respect an explicit human selection without another model call.
                schema = create_model("SelectedMajorJoint", __base__=TestJoint,
                                      category=(Literal[selected_category], Field(...)),
                                      sub_category=(Literal[tuple(CATEGORIES[selected_category])], Field(...)))
            self.chains[key] = (schema, self.model.with_structured_output(schema, method="function_calling"))
        schema, chain = self.chains[key]
        output = chain.invoke([SystemMessage(JOINT_PROMPT), HumanMessage(content=photo_content(photo_path))])
        values = output.model_dump() if isinstance(output, BaseModel) else output
        return schema.model_validate(values), "user_major" if selected_category else "model"


@lru_cache(maxsize=1)
def get_classifier():
    from dotenv import find_dotenv, load_dotenv
    from langchain_openai import ChatOpenAI
    load_dotenv(find_dotenv())
    return JointClassifier(ChatOpenAI(model=MODEL, temperature=None, reasoning_effort="low",
                                    timeout=180, max_retries=2))
