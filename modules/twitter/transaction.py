from math import radians, cos, sin, floor
from bs4 import BeautifulSoup, ResultSet
from base64 import b64decode, b64encode
from aiohttp import ClientSession
from typing import Union, List
from functools import reduce
from hashlib import sha256
from random import randint
from time import time
import re


ON_DEMAND_FILE_REGEX = re.compile(
    r"""['|\"]{1}ondemand\.s['|\"]{1}:\s*['|\"]{1}([\w]*)['|\"]{1}""",
    flags=(re.VERBOSE | re.MULTILINE)
)
INDICES_REGEX = re.compile(
    r"""(\(\w{1}\[(\d{1,2})\],\s*16\))+""",
    flags=(re.VERBOSE | re.MULTILINE)
)
MIGRATION_REGEX = re.compile(
    r"""(http(?:s)?://(?:www\.)?(twitter|x){1}\.com(/x)?/migrate([/?])?tok=[a-zA-Z0-9%\-_]+)+""",
    re.VERBOSE
)


class Cubic:
    def __init__(self, curves: List[Union[float, int]]):
        self.curves = curves


    def get_value(self, _time: Union[float, int]):
        start_gradient = end_gradient = start = mid = 0.0
        end = 1.0

        if _time <= 0.0:
            if self.curves[0] > 0.0:
                start_gradient = self.curves[1] / self.curves[0]
            elif self.curves[1] == 0.0 and self.curves[2] > 0.0:
                start_gradient = self.curves[3] / self.curves[2]
            return start_gradient * _time

        if _time >= 1.0:
            if self.curves[2] < 1.0:
                end_gradient = (self.curves[3] - 1.0) / (self.curves[2] - 1.0)
            elif self.curves[2] == 1.0 and self.curves[0] < 1.0:
                end_gradient = (self.curves[1] - 1.0) / (self.curves[0] - 1.0)
            return 1.0 + end_gradient * (_time - 1.0)

        while start < end:
            mid = (start + end) / 2
            x_est = self.calculate(self.curves[0], self.curves[2], mid)
            if abs(_time - x_est) < 0.00001:
                return self.calculate(self.curves[1], self.curves[3], mid)
            if x_est < _time:
                start = mid
            else:
                end = mid
        return self.calculate(self.curves[1], self.curves[3], mid)


    @staticmethod
    def calculate(a, b, m):
        return 3.0 * a * (1 - m) * (1 - m) * m + 3.0 * b * (1 - m) * m * m + m * m * m


class TransactionGenerator:
    def __init__(self, home_page_html: BeautifulSoup, proxy: str | None):
        self.proxy = proxy
        self.home_page_html = self.validate_response(home_page_html)

        self.DEFAULT_ROW_INDEX, self.DEFAULT_KEY_BYTES_INDICES = None, None
        self.key = None
        self.key_bytes = list()
        self.animation_key = None


    async def prepare(self):
        self.DEFAULT_ROW_INDEX, self.DEFAULT_KEY_BYTES_INDICES = await self.get_indices(self.home_page_html)
        self.key = self.get_key(response=self.home_page_html)
        self.key_bytes = list(b64decode(bytes(self.key, 'utf-8')))
        self.animation_key = self.get_animation_key(key_bytes=self.key_bytes, response=self.home_page_html)


    async def get_indices(self, home_page_html=None):
        key_byte_indices = []
        response = self.validate_response(home_page_html) or self.home_page_html
        on_demand_file = ON_DEMAND_FILE_REGEX.search(str(response))
        if on_demand_file:
            on_demand_file_url = f"https://abs.twimg.com/responsive-web/client-web/ondemand.s.{on_demand_file.group(1)}a.js"
            async with ClientSession() as session:
                r = await session.get(
                    url=on_demand_file_url,
                    headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.2 Safari/605.1.15"},
                    proxy=self.proxy,
                )
                on_demand_file_response = await r.text()
            key_byte_indices_match = INDICES_REGEX.finditer(str(on_demand_file_response))
            for item in key_byte_indices_match:
                key_byte_indices.append(item.group(2))
        if not key_byte_indices:
            raise Exception("Couldn't get animation key indices")
        key_byte_indices = list(map(int, key_byte_indices))
        return key_byte_indices[0], key_byte_indices[1:]


    def validate_response(self, response: BeautifulSoup):
        if not isinstance(response, BeautifulSoup):
            raise Exception("Unable to get Twitter Home Page")
        return response if isinstance(response, BeautifulSoup) else BeautifulSoup(response.content, 'lxml')


    def get_key(self, response=None):
        response = self.validate_response(response) or self.home_page_html
        element = response.select_one("[name='twitter-site-verification']")
        if not element:
            raise Exception("Couldn't get twitter site verification code")
        return element.get("content")


    def get_frames(self, response=None):
        response = self.validate_response(response) or self.home_page_html
        return response.select("[id^='loading-x-anim']")


    def get_2d_array(self, key_bytes: List[Union[float, int]], response, frames: ResultSet = None):
        if not frames:
            frames = self.get_frames(response)
        return [
            [int(x) for x in re.sub(r"[^\d]+", " ", item).strip().split()]
            for item in list(list(frames[key_bytes[5] % 4].children)[0].children)[1].get("d")[9:].split("C")
        ]


    def solve(self, value, min_val, max_val, rounding: bool):
        result = value * (max_val-min_val) / 255 + min_val
        return floor(result) if rounding else round(result, 2)


    def animate(self, frames, target_time):
        from_color = [float(item) for item in [*frames[:3], 1]]
        to_color = [float(item) for item in [*frames[3:6], 1]]
        from_rotation = [0.0]
        to_rotation = [self.solve(float(frames[6]), 60.0, 360.0, True)]
        frames = frames[7:]
        curves = [
            self.solve(float(item), (-1.0 if counter % 2 else 0.0), 1.0, False)
                  for counter, item in enumerate(frames)
        ]
        cubic = Cubic(curves)
        val = cubic.get_value(target_time)
        color = self.interpolate(from_color, to_color, val)
        color = [value if value > 0 else 0 for value in color]
        rotation = self.interpolate(from_rotation, to_rotation, val)
        matrix = self.convert_rotation_to_matrix(rotation[0])
        str_arr = [format(round(value), 'x') for value in color[:-1]]
        for value in matrix:
            rounded = round(value, 2)
            if rounded < 0:
                rounded = -rounded
            hex_value = self.float_to_hex(rounded)
            str_arr.append(f"0{hex_value}".lower() if hex_value.startswith(".") else hex_value if hex_value else '0')

        str_arr.extend(["0", "0"])
        animation_key = re.sub(r"[.-]", "", "".join(str_arr))
        return animation_key


    def get_animation_key(self, key_bytes, response):
        row_index = key_bytes[self.DEFAULT_ROW_INDEX] % 16
        frame_time = reduce(
            lambda num1, num2: num1*num2, [key_bytes[index] % 16 for index in self.DEFAULT_KEY_BYTES_INDICES]
        )
        arr = self.get_2d_array(key_bytes, response)
        frame_row = arr[row_index]

        target_time = float(frame_time) / 4096
        animation_key = self.animate(frame_row, target_time)
        return animation_key


    def float_to_hex(self, x):
        result = []
        quotient = int(x)
        fraction = x - quotient

        while quotient > 0:
            quotient = int(x / 16)
            remainder = int(x - (float(quotient) * 16))
            if remainder > 9:
                result.insert(0, chr(remainder + 55))
            else:
                result.insert(0, str(remainder))
            x = float(quotient)

        if fraction == 0:
            return ''.join(result)

        result.append('.')
        while fraction > 0:
            fraction *= 16
            integer = int(fraction)
            fraction -= float(integer)

            if integer > 9:
                result.append(chr(integer + 55))
            else:
                result.append(str(integer))

        return ''.join(result)


    def interpolate(self, from_list: List[Union[float, int]], to_list: List[Union[float, int]], f: Union[float, int]):
        if len(from_list) != len(to_list):
            raise Exception(f"Mismatched interpolation arguments {from_list}: {to_list}")
        out = []
        for i in range(len(from_list)):
            out.append(self.interpolate_num(from_list[i], to_list[i], f))
        return out


    def interpolate_num(self, from_val: List[Union[float, int]], to_val: List[Union[float, int]], f: Union[float, int]):
        if all([isinstance(number, (int, float)) for number in [from_val, to_val]]):
            return from_val * (1 - f) + to_val * f

        if all([isinstance(number, bool) for number in [from_val, to_val]]):
            return from_val if f < 0.5 else to_val


    def convert_rotation_to_matrix(self, rotation: Union[float, int]):
        rad = radians(rotation)
        return [cos(rad), -sin(rad), sin(rad), cos(rad)]


    def generate_transaction_id(self, method: str, path: str):
        time_now = floor((time() * 1000 - 1682924400 * 1000) / 1000)
        time_now_bytes = [(time_now >> (i * 8)) & 0xFF for i in range(4)]
        hash_val = sha256(f"{method}!{path}!{time_now}obfiowerehiring{self.animation_key}".encode()).digest()
        hash_bytes = list(hash_val)
        random_num = randint(0, 255)
        bytes_arr = [*self.key_bytes, *time_now_bytes, *hash_bytes[:16], 3]
        out = bytearray([random_num, *[item ^ random_num for item in bytes_arr]])

        return b64encode(out).decode().strip("=")
