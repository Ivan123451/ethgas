from http.cookies import SimpleCookie
from urllib.parse import urlparse
from json import loads, dumps
from bs4 import BeautifulSoup
from random import randint
import re

from .transaction import TransactionGenerator, MIGRATION_REGEX
from .xpff import XPFFHeaderGenerator
from .const import FOLLOW_FEATURES, TWEET_FEATURES, GET_TWEETS_FEATURES
from ..utils import parse_cookies, get_response_error_reason, async_sleep
from ..retry import CustomError, retry
from ..retry import have_json
from ..browser import Browser


class Twitter:
    def __init__(self, browser: Browser, twitter_token: str):
        self.browser = browser
        self.twitter_token = twitter_token

        self.twitter_session = self.browser.get_new_session(
            timeout=20,
            max_field_size=16380
        )
        self.twitter_session.headers.update({
            "Origin": "https://x.com",
            "Referer": "https://x.com/",
            "X-Twitter-Active-User": "yes",
            "X-Twitter-Auth-Type": "OAuth2Session",
            "X-Twitter-Client-Language": "en",
            "Authorization": "Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs=1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA",
            "Priority": "u=1, i",
            "Sec-Ch-Ua": '"Chromium";v="136", "Google Chrome";v="136", "Not.A/Brand";v="99"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"macOS"',
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        })
        self.twitter_session.cookie_jar.update_cookies({
            "auth_token": twitter_token
        })

        self.account_info = {}
        self.possible_actions = {
            "like": self.like,
            "repost": self.repost,
            "follow": self.follow,
            "tweet": self.tweet,
        }

        self.xpff = XPFFHeaderGenerator(user_agent=self.twitter_session.headers["User-Agent"])
        self.transaction = None


    async def complete_actions(self, actions: dict, **kwargs):
        for twitter_action in actions["actions"]:
            await self.possible_actions[twitter_action["name"]](**twitter_action["params"], **kwargs)
            if twitter_action != actions["actions"][-1]:
                await async_sleep(randint(3, 8))


    @have_json
    async def send_formatted_request(self, **kwargs):
        if kwargs.get("headers") is None:
            kwargs["headers"] = {}

        kwargs["headers"]["X-Client-Transaction-Id"] = self.transaction.generate_transaction_id(
            method=kwargs["method"],
            path=urlparse(kwargs["url"]).path
        )
        if self.twitter_session.cookie_jar.filter_cookies().get("guest_id"):
            kwargs["headers"]["X-Xp-Forwarded-For"] = self.xpff.generate_xpff(
                guest_id=self.twitter_session.cookie_jar.filter_cookies()["guest_id"].value,
            )

        return await self.browser.send_request(
            session=self.twitter_session,
            **kwargs,
        )


    async def login(self, retry: int = 0):
        if self.account_info:
            return

        elif not self.twitter_token:
            raise CustomError(f'No twitter token provided')

        r = await self.twitter_session.get(
            url="https://api.x.com/graphql/178EtFdhcGqmoyzKL4muaA/Viewer",
            proxy=self.browser.proxy,
        )

        cookie = SimpleCookie()
        for header in r.headers.getall("Set-Cookie", []):
            cookie.load(header)

        csrf_token = cookie['ct0'].value if cookie.get('ct0') else None
        if not csrf_token:
            raise Exception("Failed to parse CSRF token")
        self.twitter_session.headers["X-Csrf-Token"] = csrf_token

        if cookie.get('guest_id'):
            for new_cookie_name in ["guest_id_ads", "guest_id_marketing"]:
                self.twitter_session.cookie_jar.update_cookies({
                    new_cookie_name: cookie['guest_id'].value
                })

        r = await self.twitter_session.get(
            url="https://x.com/home",
            headers={"Authorization": ""},
            proxy=self.browser.proxy,
        )
        soup = BeautifulSoup(await r.text(), "lxml")
        for script in soup.findAll('script'):
            if "window.__INITIAL_STATE__" in script.text:
                twitter_json = loads(script.text[:script.text.find(";window.__META_DATA__")].removeprefix("window.__INITIAL_STATE__="))
                accounts_list = list(twitter_json["entities"]["users"]["entities"].values())
                if accounts_list:
                    self.account_info = accounts_list[0]
                else:
                    break

        if not self.account_info:
            if not retry:
                return await self.login(retry=retry+1)
            raise CustomError(f'Bad twitter token')

        # for x-client-id
        migration_url = soup.select_one("meta[http-equiv='refresh']")
        migration_redirection_url = re.search(MIGRATION_REGEX, str(migration_url)) or re.search(MIGRATION_REGEX, str(await r.text()))
        if migration_redirection_url:
            r = await self.twitter_session.get(
                url=migration_redirection_url.group(0),
                headers={"Authorization": ""},
                proxy=self.browser.proxy,
            )
            soup = BeautifulSoup(await r.text(), 'lxml')

        migration_form = soup.select_one("form[name='f']") or soup.select_one(f"form[action='https://x.com/x/migrate']")
        if migration_form:
            r = await self.twitter_session.request(
                method=migration_form.attrs.get("method", "POST"),
                url=migration_form.attrs.get("action", 'https://x.com/x/migrate'),
                data={
                    input_field.get("name"): input_field.get("value")
                    for input_field in migration_form.select("input")
                },
                headers={"Authorization": ""},
                proxy=self.browser.proxy,
            )
            soup = BeautifulSoup(await r.text(), 'lxml')

        self.transaction = TransactionGenerator(soup, self.browser.proxy)
        await self.transaction.prepare()


    async def authorize(self, auth_link: str):
        r = await self.send_formatted_request(
            method="GET",
            url=auth_link.replace("https://x.com/i/oauth2/authorize", "https://x.com/i/api/2/oauth2/authorize"),
        )
        auth_data = await r.json()
        if auth_data.get("auth_code") is None:
            raise Exception(f"Twitter Authorization failed: {auth_data}")

        r = await self.send_formatted_request(
            method="POST",
            url="https://x.com/i/api/2/oauth2/authorize",
            data={
                "approval": True,
                "code": auth_data["auth_code"],
            },
        )
        resp = await r.json()
        if resp.get("redirect_uri") is None:
            raise Exception(f'Bad response in second twitter authorize: {get_response_error_reason(resp)}')

        return resp["redirect_uri"]


    @retry(source="Twitter", sleep_on_error=5)
    async def like(self, tweet_id: str):
        r = await self.send_formatted_request(
            method="POST",
            url="https://x.com/i/api/graphql/lI07N6Otwv1PhnEgXILM7A/FavoriteTweet",
            json={
                "variables": {"tweet_id": tweet_id},
                "queryId": "lI07N6Otwv1PhnEgXILM7A"
            },
        )
        resp = await r.json()

        error_text = get_response_error_reason(resp)
        if (
                resp != {"data": {"favorite_tweet": "Done"}} and
                "has already favorited tweet" not in error_text
        ):
            raise Exception(f'Failed to like tweet: {error_text}')


    @retry(source="Twitter", sleep_on_error=5)
    async def repost(self, tweet_id: str):
        r = await self.send_formatted_request(
            method="POST",
            url="https://x.com/i/api/graphql/ojPdsZsimiJrUGLR1sjUtA/CreateRetweet",
            json={
                "variables": {
                    "tweet_id": tweet_id,
                    "dark_request": False
                },
                "queryId": "ojPdsZsimiJrUGLR1sjUtA"
            },
        )
        resp = await r.json()
        error_text = get_response_error_reason(resp)
        if (
                not resp.get("data", {}).get("create_retweet", {}).get("retweet_results", {}).get("result", {}).get("rest_id") and
                "You have already retweeted this Tweet" not in error_text
        ):
            raise Exception(f'Failed to repost tweet: {error_text}')


    @retry(source="Twitter", sleep_on_error=5)
    async def follow(self, username: str):
        user_id = self.get_user_id(username)
        r = await self.send_formatted_request(
            method="POST",
            url="https://x.com/i/api/1.1/friendships/create.json",
            params={
                **FOLLOW_FEATURES,
                'user_id': user_id,
            },
            headers={"Referer": f"https://x.com/{username}"}
        )
        resp = await r.json()
        if not resp.get("id"):
            raise Exception(f'Failed to follow @{username}: {get_response_error_reason(resp)}')


    @retry(source="Twitter", sleep_on_error=5)
    async def tweet(self, tweet_text: str):
        r = await self.send_formatted_request(
            method="POST",
            url="https://x.com/i/api/graphql/f4NGXqNlXoGYCWploMNtlQ/CreateTweet",
            json={
                "variables": {
                    "tweet_text": tweet_text,
                    "dark_request": False,
                    "media": {"media_entities": [], "possibly_sensitive": False},
                    "semantic_annotation_ids": [],
                    "disallowed_reply_options": None
                },
                "features": TWEET_FEATURES,
                "queryId": "f4NGXqNlXoGYCWploMNtlQ"
            },
            headers={
                "referer": "https://x.com/compose/post",
            },
        )
        resp = await r.json()
        if not resp.get("data", {}).get("create_tweet", {}).get("tweet_results", {}).get("result", {}).get("rest_id"):
            error_text = get_response_error_reason(resp)
            post_id = None
            if error_text == "Status is a duplicate. (187)":
                post_id = await self.find_user_tweet(user_id=self.account_info["id_str"], tweet_text=tweet_text)

            if not post_id:
                raise Exception(f'Failed to post tweet: {error_text}')

        else:
            post_id = resp["data"]["create_tweet"]["tweet_results"]["result"]["rest_id"]

        tweet_link = f"https://x.com/{self.account_info['screen_name']}/status/{post_id}"
        # logger.debug(f'[+] Twitter | Post tweet {tweet_link}')
        return tweet_link


    @retry(source="Twitter", sleep_on_error=5)
    async def change_name(self, username: str):
        r = await self.send_formatted_request(
            method="POST",
            url="https://api.x.com/1.1/account/update_profile.json",
            params={
                "birthdate_day": self.account_info["birthdate"]["day"],
                "birthdate_month": self.account_info["birthdate"]["month"],
                "birthdate_year": self.account_info["birthdate"]["year"],
                "birthdate_visibility": self.account_info["birthdate"]["visibility"],
                "birthdate_year_visibility": self.account_info["birthdate"]["year_visibility"],
                "displayNameMaxLength": 50,
                "name": username,
                "description": self.account_info["description"],
                "location": "",
            },
        )
        resp = await r.json()
        if not resp.get("id"):
            raise Exception(f'Failed to change name: {get_response_error_reason(resp)}')


    async def get_user_id(self, username: str):
        r = await self.send_formatted_request(
            method="GET",
            url="https://x.com/i/api/graphql/1sAf0uU4-B2ZLJGUX5O7LQ/ProfileSpotlightsQuery",
            params={'variables': f'{{"screen_name":"{username}"}}'},
        )
        resp = await r.json()
        if not resp.get("data", {}).get("user_result_by_screen_name", {}).get("result", {}).get("rest_id"):
            raise Exception(f'Failed to get @{username} id: {get_response_error_reason(resp)}')

        return resp["data"]["user_result_by_screen_name"]["result"]["rest_id"]


    async def get_user_tweets(self, user_id: str):
        r = await self.send_formatted_request(
            method="GET",
            url="https://x.com/i/api/graphql/qRZZ3tIWQobwfvBFTnToOA/UserTweets",
            params={
                "variables": dumps({
                    "userId": user_id,
                    "count": 20,
                    "includePromotedContent": True,
                    "withQuickPromoteEligibilityTweetFields": True,
                    "withVoice": True
                }, separators=(',', ":")),
                **GET_TWEETS_FEATURES
            },
        )
        resp = await r.json()
        instruction = next(
            (
                inst for inst in resp["data"]["user"]["result"]["timeline"]["timeline"]["instructions"]
                if inst.get("type") == "TimelineAddEntries"
            ), None
        )
        if not instruction: return []

        return [
            item["content"]["itemContent"]["tweet_results"]["result"]["legacy"] for item in instruction["entries"]
            if item["content"].get("itemContent")
        ]


    async def find_user_tweet(self, user_id: str, tweet_text: str):
        tweets = await self.get_user_tweets(user_id)

        return next(
            (
                tweet["id_str"] for tweet in tweets
                if (
                    tweet["full_text"] == tweet_text
                    or tweet_text in [url["expanded_url"] for url in tweet["entities"]["urls"]]
            )
            ), None
        )


    def _set_cookies(self):
        pass