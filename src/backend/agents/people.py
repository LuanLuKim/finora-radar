"""Replace people in source text with stable labels, so a model can compare who paid without learning who they are."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

LABEL = 'Người'
SHORT = '(trùng tên gọi)'      # only the given name was written, so the link to that person is likely, not certain
_LABELLED = re.compile(rf'\b{LABEL} [A-Z]{{1,2}}\b')
_EMAIL = re.compile(r'[\w.%+\-]+@[\w.\-]+\.[A-Za-z]{2,}')
_PHONE = re.compile(r'(?<![\w-])(?:\+?84[ .()-]*|0)(?:[0-9*xX][ .()-]*){8,10}(?!\w)')
_LONG_NUMBER = re.compile(r'(?<![\w-])\d{9,19}(?![\w-])')      # card, account or citizen numbers
_ADDRESS = re.compile(
    r'(?:\b(?:địa chỉ|dia chi|đ/c|d/c|sống tại|song tai|ở tại|o tai)\b[^.;\n]*|'
    r'\b(?:số nhà|so nha|ngõ|ngo|ngách|ngach|hẻm|hem|phường|phuong|quận|quan)\s+(?:số\s+|so\s+)?\d+[\w/]*|'
    r'\b(?:đường|phố|phường|quận|huyện|thôn)\s+(?-i:[A-ZÀ-ỸĐ])[\wÀ-ỹ]*(?:\s+(?-i:[A-ZÀ-ỸĐ])[\wÀ-ỹ]*){0,3}|'
    r'\b\d+[\w/]*\s+(?:đường|duong|phố|ngõ|ngo|ngách|ngach|hẻm|hem)\s+[^.,;\n]*)', re.I)
_WORD = re.compile(r'[^\W\d_]+')

_SURNAMES = frozenset('''vien hua son ung banh truong tong to kim lai mach mau ngu nguy nhu quang thi tu uong vi vinh nguyen tran le pham hoang huynh phan vu vo dang bui do ho ngo duong ly truong dinh luong
lam mai trinh doan dao ta cao chau quach luu thai kieu trieu tang to tong chu ong au luc khuong thach nghiem
mac ha la thieu tieu quan bach giang phung ton la an cu vuong van khong viet nong'''.split())
_KIN = frozenset('anh chi em co chu bac ong ba me vo chong con chau ban di cau thim mo sep cu'.split())
# Words an accountant or a bank memo uses. A capitalised or upper-case word outside this list next to a surname or a
# form of address is treated as a name. Missing a business word hides it; it never exposes anybody.
_BUSINESS = frozenset('''
ck tt tien hang don mua ban tra thanh toan chuyen khoan nhan gui thu ho phi ship cod coc dat truoc con lai phan dot lan
hai ba bon nam mot muoi gop chung cho cua khach shop cua hang so ma hoa don hd ngay thang nam nay qua hom kia mai sang
chieu toi trua ca tuan cuoi dau giu bao gia giam khuyen mai tang the vi ngan hang sao ke tai khoan stk noi dung ho tro
kiem ke doi soat quyet toan lo bang ke hoan huy doi lay them bot thieu du dung sai nham loi mang khong co chua da se dang
duoc bi va voi la thi ma nhu khi neu vi do ve di den ra vao len xuong o tai tu theo gom ca rieng cung mau size ao quan
giay dep vay dam tui mu non do den xanh vang trang hong tim nau kem be cai chiec bo hop thung kien web pos zalo facebook
shopee lazada tiktok sendo grab momo vnpay zalopay onepay vietqr qr ghn ghtk jnt vtp viettel post express sach vo but
nha hang buu cuc kho giao tre som muon hen gap khan le van phong cong ty tnhh cp nvl xac nhan yeu cau bien nhan ban giao
phieu chung tu goc duyet kiem tra xu ly tam ung ket so du no cu moi xin loi cam on nhe a oi roi day kia nay no minh em
gach dau hinh anh tin nhan goi dien thoai sdt lien he bao cao he thong may cat gio phut giay dong nghin trieu k tr vnd vat
thue hoa hong san phat bu tru cau khau dich vu quang cao trong ngoai tren duoi giua truoc sau khac nguoi quen thay dum
gium mua ho nho tra lai nua luon lien bi mat hong vo rach tu choi bom hang khong nhan chuyen hoan hoan ve nhap'''.split())

# Given names that are also business words without their accents. Next to a surname or form of address they are names.
_GIVEN = frozenset('''thi van lan hoa hong bao minh duyet xuan ngoc ha thu nam mai sang giang an binh son long tuan hung
dung thang nhan thanh hai vang trang nga linh huong hanh hien hoang quoc duc tam phuc kien nhung tin dat anh tho gia tra my huy quan ngan quang vinh khanh trung cuong thuy bich'''.split())


def fold(text: str) -> str:
    """Lower case without diacritics; one output character per input character for Vietnamese text."""
    text = unicodedata.normalize('NFC', text).replace('đ', 'd').replace('Đ', 'D')
    return ''.join(unicodedata.normalize('NFD', char)[0] for char in text).lower()


def _key(name: str) -> str:
    return ' '.join(fold(name).split())


def without_labels(text: str) -> str:
    """Labels are written by Finora and name nobody."""
    return _LABELLED.sub('khách', text)


class People:
    """One label per person within one case. The mapping never leaves the server."""

    def __init__(self, names: Iterable[str] = (), *, wording: Iterable[str] = ()) -> None:
        self._labels: dict[str, str] = {}
        # A letter somebody wrote on its own ("nhà A") must not also be the label of a person.
        self._taken = {letter.upper() for text in wording for letter in re.findall(r'(?<!\w)[a-z](?!\w)', fold(text))}
        self._next = 0
        self._known: set[str] = set()
        for name in names:
            self.know(name)

    def know(self, name: str | None) -> None:
        """Recognise a name taken from a structured field wherever it is repeated in text."""
        key = _key(name or '')
        if len(key) >= 2:
            self._known.add(key)

    def label(self, name: str | None) -> str | None:
        key = _key(name or '')
        if not key:
            return None
        if key not in self._labels:
            while True:
                index, self._next = self._next, self._next + 1
                letters = chr(65 + index % 26) if index < 26 else chr(64 + index // 26) + chr(65 + index % 26)
                if letters not in self._taken:
                    break
            self._labels[key] = f'{LABEL} {letters}'
        return self._labels[key]

    def _short(self, text: str) -> str | None:
        """The one known person called by this given name, if there is exactly one."""
        end = ' ' + _key(text)
        owners = {self.label(name) for name in sorted(self._known) if name.endswith(end)}
        return f'{owners.pop()} {SHORT}' if len(owners) == 1 else None

    def text(self, value: str | None) -> str | None:
        """Keep the wording, amounts, order codes and kinship; replace names, contacts and addresses."""
        if not isinstance(value, str) or not value.strip():
            return None
        value = ' '.join(unicodedata.normalize('NFC', value).split())
        value = _EMAIL.sub('[email]', value)
        value = _PHONE.sub('[số điện thoại]', value)
        value = _LONG_NUMBER.sub('[số riêng]', value)
        value = _ADDRESS.sub('[địa chỉ]', value)
        spans = self._spans(value)
        for start, end in reversed(spans):
            name = value[start:end]
            label = self.label(name) if _key(name) in self._known else self._short(name) or self.label(name)
            value = value[:start] + '\0' + label + '\0' + value[end:]
        return value.replace('\0', '')

    def _spans(self, value: str) -> list[tuple[int, int]]:
        folded = fold(value)
        taken: list[tuple[int, int]] = []

        def add(start: int, end: int) -> None:
            if not any(start < b and a < end for a, b in taken):
                taken.append((start, end))

        for name in sorted(self._known, key=lambda item: (-len(item), item)):
            for match in re.finditer(rf'(?<!\w){re.escape(name)}(?!\w)', folded):
                add(*match.span())
        short = {' '.join(name.split()[-size:]) for name in self._known for size in (1, 2, 3) if len(name.split()) > size}
        words = list(_WORD.finditer(value))
        shouting = value.upper() == value

        def name_like(index: int) -> bool:
            if index >= len(words):
                return False
            word = words[index][0]
            return (fold(word) not in _BUSINESS or fold(word) in _GIVEN) and len(word) > 1 and (shouting or word[0].isupper())

        def joined(index: int) -> bool:
            return not value[words[index - 1].end():words[index].start()].strip()

        # Two or more words of a known name, without the surname.
        for size in (3, 2):
            for at in range(len(words) - size + 1):
                span = words[at].start(), words[at + size - 1].end()
                if ' '.join(folded[span[0]:span[1]].split()) in short and name_like(at):
                    add(*span)
        index = 0
        while index < len(words):
            word = fold(words[index][0])
            begin = None
            if word in _SURNAMES and (shouting or words[index][0][0].isupper()) and name_like(index + 1) and joined(index + 1):
                begin = index
            elif (word in _KIN and index + 1 < len(words) and joined(index + 1)
                  and (name_like(index + 1) or fold(words[index + 1][0]) in short)):
                begin = index + 1
            if begin is None:
                index += 1
                continue
            last = begin + (1 if begin == index else 0)
            while last + 1 < len(words) and last - begin < 3 and name_like(last + 1) and joined(last + 1):
                last += 1
            add(words[begin].start(), words[last].end())
            index = last + 1
        return sorted(taken)
