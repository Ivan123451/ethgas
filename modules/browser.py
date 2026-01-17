from aiohttp import ClientSession, ClientTimeout

from modules import DataBase
from modules.retry import retry, have_json


class Browser:

    def __init__(self, proxy: str, address: str, db: DataBase):
        self.max_retries = 5
        self.address = address
        self.db = db

        if proxy not in ['https://log:pass@ip:port', 'http://log:pass@ip:port', 'log:pass@ip:port', '', None]:
            self.proxy = "http://" + proxy.removeprefix("https://").removeprefix("http://")
        else:
            self.proxy = None

        self.sessions = []
        self.session = self.get_new_session()


    def get_new_session(self, timeout: int = 60, max_field_size: int = 8190):
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36",
            "Origin": "https://www.ethgas.com",
            "Referer": "https://www.ethgas.com/",
        }

        session = ClientSession(
            headers=headers,
            timeout=ClientTimeout(timeout),
            max_field_size=max_field_size,
        )

        self.sessions.append(session)
        return session


    async def close_sessions(self):
        for session in self.sessions:
            await session.close()


    @have_json
    async def send_request(self, **kwargs):
        if kwargs.get("session"):
            session = kwargs["session"]
            del kwargs["session"]
        else:
            session = self.session

        if kwargs.get("method"): kwargs["method"] = kwargs["method"].upper()
        if self.proxy:
            kwargs["proxy"] = self.proxy

        return await session.request(**kwargs)


    @retry(source="Browser")
    async def verify_ref_code(self, ref_code: str):
        r = await self.send_request(
            method="GET",
            url=f'https://www.ethgas.com/rewards/api/user/referral/verify?code={ref_code}',
        )
        resp = await r.json()
        if resp.get("valid") is None:
            raise Exception(f'Failed to verify referral code: {resp}')
        return resp["valid"]


    @retry(source="Browser")
    async def get_twitter_auth_link(self, ref_code: str | None):
        if ref_code:
            params = {"referralCode": ref_code}
        else:
            params = None
        r = await self.send_request(
            method="GET",
            url=f'https://www.ethgas.com/rewards/api/user/x/login/',
            params=params,
        )
        resp = await r.json()
        if resp.get("url") is None:
            raise Exception(f'Failed to get twitter auth link: {resp}')
        return resp["url"]


    @retry(source="Browser")
    async def get_account_info(self):
        r = await self.session.get(
            url='https://www.ethgas.com/rewards/api/user/info',
            proxy=self.proxy,
        )
        if await r.text() == "Unauthorized":
            raise Exception(f'Failed to authorize with twitter')

        resp = await r.json()
        if resp.get("user") is None:
            raise Exception(f'Failed to get account info: {resp}')
        return resp["user"]


    @retry(source="Browser")
    async def get_user_info(self):
        r = await self.send_request(
            method="GET",
            url='https://www.ethgas.com/rewards/api/point/quests/user',
        )
        resp = await r.json()
        if resp.get("quests") is None or resp.get("total_points") is None:
            raise Exception(f'Failed to get user info: {resp}')
        return resp


    @retry(source="Browser")
    async def get_quests(self):
        r = await self.send_request(
            method="GET",
            url='https://www.ethgas.com/rewards/api/point/quests/?category=key',
        )
        resp = await r.json()
        if resp.get("quests") is None:
            raise Exception(f'Failed to get quests: {resp}')
        return resp["quests"]


    @retry(source="Browser")
    async def link_wallet(self, nonce: str, signature: str, secondary: bool = False):
        r = await self.send_request(
            method="POST",
            url='https://www.ethgas.com/rewards/api/user/wallet' + ("/secondary" if secondary else ""),
            json={
                "address": self.address,
                "nonceHash": nonce,
                "signature": signature,
            },
        )
        resp = await r.json()
        if resp != {"linked": True}:
            raise Exception(f'Failed to link wallet: {resp}')


    @retry(source="Browser")
    async def check_is_followed(self, name: str):
        r = await self.send_request(
            method="GET",
            url=f'https://www.ethgas.com/rewards/api/point/quests/x/follow/{name}',
        )
        resp = await r.json()
        if resp.get("success") is None:
            raise Exception(f'Failed to check is followed: {resp}')
        return resp


    @retry(source="Browser")
    async def get_report(self):
        r = await self.send_request(
            method="GET",
            url='https://www.ethgas.com/rewards/api/point/report',
        )
        return (await r.json()).get('report')


    @retry(source="Browser")
    async def generate_report(self):
        r = await self.send_request(
            method="GET",
            url='https://www.ethgas.com/rewards/api/point/report/generate',
        )
        resp = await r.json()
        if resp.get("status") is None:
            raise Exception(f'Failed to generate report: {resp}')
        return resp


    @retry(source="Browser")
    async def get_report_status(self):
        r = await self.send_request(
            method="GET",
            url='https://www.ethgas.com/rewards/api/point/report/status',
        )
        resp = await r.json()
        if resp.get("status") is None:
            raise Exception(f'Failed to get report status: {resp}')
        return resp


    @retry(source="Browser")
    async def verify_twitter_post(self, twitter_link: str, quest_name: str):
        r = await self.send_request(
            method="POST",
            url='https://www.ethgas.com/api/point/quests/x/link/',
            json={
                "quest_name": quest_name,
                "link": twitter_link
            },
        )
        resp = await r.json()
        if resp.get("success") is not True:
            raise Exception(f'Failed to verify twitter post: {resp}')


    @retry(source="Browser")
    async def get_status_twitter_post(self, quest_name: str):
        r = await self.send_request(
            method="GET",
            url=f'https://www.ethgas.com/rewards/api/point/quests/x/link?quest_name={quest_name}',
        )
        resp = await r.json()
        if resp.get("status") is None:
            raise Exception(f'Failed to get twitter post status: {resp}')

        return resp


    @retry(source="Browser")
    async def claim_gas_points(self):
        r = await self.send_request(
            method="GET",
            url='https://www.ethgas.com/rewards/api/point/quests/gas/claim',
        )
        resp = await r.json()
        if resp.get("points") is None:
            raise Exception(f'Failed to claim gas points: {resp}')

        return resp["points"]


    @retry(source="Browser")
    async def verify_handle(self):
        r = await self.send_request(
            method="GET",
            url='https://www.ethgas.com/rewards/api/point/quests/x/handle/tag',
        )
        resp = await r.json()
        if resp.get("success") is not True:
            raise Exception(f'Failed to verify twitter name: {resp}')
