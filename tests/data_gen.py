"""Faker による合成データの生成。実データは使わない。"""

from faker import Faker

from kakuremino.models import EntityType


def make_document(seed: int) -> tuple[str, list[tuple[str, EntityType]]]:
    """合成した文書と、そこに含まれる秘匿情報を返す。"""
    fake = Faker("ja_JP")
    fake.seed_instance(seed)
    company, name, other = fake.company(), fake.name(), fake.name()
    address, phone, email = fake.address(), fake.phone_number(), fake.ascii_company_email()
    amount = f"{fake.random_int(1000, 9_999_999):,}円"
    text = (
        f"{company}　営業部　{name} 様\r\n\r\n"
        f"お見積金額は{amount}（税別）です。納品先：{address}\n"
        f"担当：**{other}**（{phone}／{email}）\n{name}様、{company}の皆さまによろしく。"
    )
    words = [
        (company, EntityType.ORG),
        (name, EntityType.PERSON),
        (other, EntityType.PERSON),
        (address, EntityType.ADDRESS),
        (phone, EntityType.PHONE),
        (email, EntityType.EMAIL),
        (amount, EntityType.AMOUNT),
    ]
    return text, words
