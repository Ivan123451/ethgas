from random import randint, choice
from loguru import logger
from os import urandom
from time import time

from modules.twitter import Twitter
from modules.browser import Browser
from modules.wallet import Wallet
from modules.utils import async_sleep
from modules.retry import retry, CustomError

from settings import SLEEP_AFTER_QUEST, GENERATE_REPORT, TWITTER_POST


class ETHGas:

    def __init__(self, wallet: Wallet, browser: Browser, twitter: Twitter):
        self.wallet = wallet
        self.browser = browser
        self.twitter = twitter

        self.acc_info = {}


    async def run(self, mode: int):
        status = False
        await self.login()
        if mode == 1:
            status = await self.complete_quests()
        elif mode == 2:
            status = await self.generate_report()

        user_info = await self.browser.get_user_info()
        self.log_message(f'Total beans: <green>{user_info["total_points"]}</green>')
        await self.wallet.db.append_report(encoded_pk=self.wallet.encoded_pk, text=f"\n🌱 Beans: <b>{user_info['total_points']}</b>")

        return status


    @retry(source="ETHGas")
    async def login(self):
        ref_code = await self.wallet.db.get_ref_code(self.wallet.address)

        if ref_code and not await self.browser.verify_ref_code(ref_code):
            raise CustomError(f'Referral code "{ref_code}" is not valid')

        await self.twitter.login()
        self.log_message(f'Twitter | Authorized <white>@{self.twitter.account_info["screen_name"]}</white>')

        twitter_auth_link = await self.browser.get_twitter_auth_link(ref_code)
        login_link = await self.twitter.authorize(twitter_auth_link)
        await self.browser.session.get(login_link, proxy=self.browser.proxy)

        self.acc_info = await self.browser.get_account_info()
        await self.wallet.db.add_ref_code(self.acc_info["referralCode"], self.wallet.address)

        if ref_code:
            ref_str = f" (Ref Code <white>{ref_code}</white>)"
            await self.wallet.db.increase_ref_code(ref_code)
        else:
            ref_str = ""

        self.log_message(f'ETH Gas | <white>@{self.twitter.account_info["screen_name"]}</white> connected{ref_str}')
        await self.wallet.db.append_report(
            encoded_pk=self.wallet.encoded_pk,
            text=f"connected twitter @{self.twitter.account_info['screen_name']}",
            success=True
        )

        return True


    @retry(source="ETHGas")
    async def complete_quests(self):
        quests = await self.browser.get_quests()
        user_info = await self.browser.get_user_info()

        completed_quests = [quest["quest_name"] for quest in user_info["quests"] if quest["completed"]]
        while quests:
            uncompleted_quests = [quest["quest_name"] for quest in quests]
            quest = quests.pop(0)
            user_quest = next((
                user_quest for user_quest in user_info["quests"]
                if user_quest["quest_name"] == quest["quest_name"]
            ), None)
            try:
                if quest["quest_name"] in completed_quests + ["generate_gas_report"]:
                    if quest["quest_name"] == "link_primary_wallet":
                        if self.wallet.address.lower()[2:] not in [self.acc_info["walletAddress"]] + self.acc_info["subWalletAddresses"]:
                            await self.link_wallet(secondary=True)
                            self.log_message(f'ETH Gas | Connected secondary wallet', level="INFO")
                            await self.wallet.db.append_report(
                                encoded_pk=self.wallet.encoded_pk,
                                text=f"connected secondary wallet",
                                success=True
                            )
                    continue

                elif any([locked_quest_name in uncompleted_quests for locked_quest_name in user_quest["locked_by"]]): # if not all locked_quests checked
                    quests.append(quest)
                    continue

                elif any([locked_quest_name not in completed_quests for locked_quest_name in user_quest["locked_by"]]): # if any of locked_quests not completed
                    locked_uncompleted_quests = " & ".join([
                        quest["display_name"]
                        for quest in user_info["quests"]
                        if (
                                quest["quest_name"] in user_quest["locked_by"] and
                                not quest["completed"] and
                                quest["quest_name"] not in completed_quests
                        )
                    ])
                    self.log_message(
                        f'To complete "<white>{quest["display_name"]}</white>" you first need to complete: <white>{locked_uncompleted_quests}</white>',
                        level="ERROR"
                    )
                    await self.wallet.db.append_report(
                        encoded_pk=self.wallet.encoded_pk,
                        text=f"«<i>{quest['display_name']}</i>>»",
                        success=False
                    )
                    continue

                elif (
                        not TWITTER_POST["to_post"] and (
                                quest["quest_name"].startswith("x_share_") or
                                quest["quest_name"].startswith("x_quote_")
                        )
                ):
                    continue


                # QUESTS
                elif quest["quest_name"] == "link_primary_wallet":
                    await self.link_wallet()

                elif quest["quest_name"] == "historical_gas_spent":
                    quest["points"] = await self.browser.claim_gas_points()

                elif quest["quest_name"] == "x_quote_open_gas":
                    templates = [
                        "ETHGas is introducing the Open Gas Initiative, letting protocols incentivize their users to grow onchain adoption while ending gas fees anxiety for good.\n    \n[TAG PROTOCOLS WHO SHOULD JOIN]… are you in? 👀\n\nJoin Open Gas: https://www.ethgas.com/open-gas/\n",
                        "Summoning my favourite protocols [TAG PROTOCOLS WHO SHOULD JOIN] to join the movement!\n\nETHGas is introducing the Open Gas Initiative, eliminating gas fees from the end-user experience\n\nLearn more: https://www.ethgas.com/open-gas/\n",
                        "Introducing the Open Gas Initiative by ETHGas — a path to a frictionless onchain experience.\n\n[TAG PROTOCOLS WHO SHOULD JOIN]… it's your time to step up and sponsor gas for users.⚡\n\nGet started here: https://www.ethgas.com/open-gas/\n"
                    ]
                    protocols_list = [
                        "Uniswap", "aave", "opensea", "solana", "Starknet", "LidoFinance", "ether_fi", "ether_fi",
                        "ethena_labs", "MorphoLabs", "CurveFinance", "OndoFinance", "RenzoProtocol", "Orbiter_Finance",
                        "synthetix", "Polkadot", "SushiSwap", "dYdX", "LC", "0xProject", "PancakeSwap", "1inch",
                        "MetaMask", "avax", "binance", "Cardano", "zapper_fi", "rainbowdotme", "zora", "Balancer",
                    ]
                    protocols_str = " ".join([
                        "@" + protocols_list.pop(randint(0, len(protocols_list) - 1))
                        for _ in range(3)
                    ])
                    twitter_link = await self.twitter.tweet(
                        choice(templates).replace('[TAG PROTOCOLS WHO SHOULD JOIN]', protocols_str)
                    )

                    await self._verify_tweet(twitter_link, quest_name=quest["quest_name"])


                elif quest["quest_name"] == "x_share_gas_id":
                    report = await self.browser.get_report()
                    templates = [
                        "Just unlocked my Gas ID via ETHGas 🪪\n\nI'm a {gassGrade} Jack with {gasSpent} ETH spent on gas since Beacon Chain - now fueling my climb to the Gasless Future and earned {bonusAmt} Beans already. \n\nReveal yours at {referralLink}\n",
                        "Discovered my Gas ID via ETHGas - turning my gas spend into rewards 🫘\n\nAs a {gassGrade} Jack, I've spent {gasSpent} ETH on gas but earned {bonusAmt} Beans back.\n\nGet your Gas ID and Beans here: {referralLink}\n",
                        "Leveled up in the Great Gas Reckoning with ETHGas! 💪\n\n{gassGrade} Jack status: {gasSpent} ETH gas spent, {bonusAmt} Beans earned—supporting the Gasless Future!\n\nClaim your Gas ID at {referralLink}\n"
                    ]
                    twitter_link = await self.twitter.tweet(
                        choice(templates).format(
                            gassGrade=report["gassy_grade"].title(),
                            gasSpent=round(int(report["gas_spent_in_wei"]) / 1e18, 4),
                            bonusAmt=next((
                                user_quest["claimable_beans"] for user_quest in user_info["quests"]
                                if user_quest["quest_name"] == "historical_gas_spent"
                            ), 0),
                            referralLink="www.ethgas.com/community/gas-report?referral=" + self.acc_info["referralCode"]
                        )
                    )
                    await self._verify_tweet(twitter_link, quest_name=quest["quest_name"])


                elif quest["quest_name"] == "x_share_referral":
                    templates = [
                        "Escaping high gas fees one bean at a time! 🫘\n\nI'm on Gassy Jack's quest - stacking beans and climbing toward a Gasless Future. Join the adventure, complete quests, and grow with us 🌱\n\n{referralLink}",
                        "No more gas drama—let's build a better future!⛽️🚫\n\nI'm collecting beans to help Gassy Jack's Gasless Future mission. Share the quest, earn rewards, and join the community climb 🧗\n\n{referralLink}",
                        "Quest mode activated! ✅ \n\nStacking beans and building alliances for Gassy Jack's beanstalk climb. Build a Gasless Future and unlock rewards together. LFGGasless! 🚀\n\n{referralLink}",
                        "The beanstalk is sprouting stronger! ✨\n\nTeaming up with Gassy Jack to climb the beanstalk. Collect beans through quests and unlock epic rewards in our gas-free world. Who's in?👀\n    \n{referralLink}",
                        "Tired of those crazy gas fees? ⛽️\nI'm teaming up with Gassy Jack on his mission to build a Gasless Future. Collect beans, tackle quests, and unlock rewards by joining us. Let's grow this together! 💪\n\n{referralLink}",
                        "Every quest adds strength to the soil!\n    \nI'm collecting beans to fuel Gassy Jack's climb out of the gassy world 💨 Invite others to multiply the growth and share in the rewards. Jump in now👇\n\n{referralLink}"
                    ]
                    twitter_link = await self.twitter.tweet(
                        choice(templates).format(
                            referralLink=f"www.ethgas.com/community/onboarding?referral={self.acc_info['referralCode']}\n\nwww.ethgas.com/community/onboarding?referral={self.acc_info['referralCode']}"
                        )
                    )
                    await self._verify_tweet(twitter_link, quest_name=quest["quest_name"])


                elif quest["quest_name"] == "x_handle_tag_ethgas":
                    if " | ETHGas ⛽" not in self.twitter.account_info['screen_name']:
                        await self.twitter.change_name(f"{self.twitter.account_info['screen_name']} | ETHGas ⛽")
                    await self.browser.verify_handle()

                elif quest["quest_name"].startswith("x_follow"):
                    resp = await self.browser.check_is_followed(quest["quest_name"].removeprefix("x_follow_"))
                    if not resp["success"] and resp["error"] != "quest is already completed":
                        raise Exception(str(resp))

                else:
                    self.log_message(f'Unsupported quest "<white>{quest["display_name"]}</white>"', level="ERROR")
                    continue

                completed_quests += quest["quest_name"]
                self.log_message(
                    f'Completed quest "<blue>{quest["display_name"]}</blue>" <green>+{quest["points"]} Points</green>',
                    level="INFO"
                )
                await self.wallet.db.append_report(
                    encoded_pk=self.wallet.encoded_pk,
                    text=f"<b>+{quest['points']}</b> «<i>{quest['display_name']}</i>>»",
                    success=True
                )

            except Exception as err:
                self.log_message(f'Failed to complete quest "<white>{quest["display_name"]}</white>": {err}', level="ERROR")
                await self.wallet.db.append_report(
                    encoded_pk=self.wallet.encoded_pk,
                    text=f"«<i>{quest['display_name']}</i>>»",
                    success=False
                )

            if not quests:
                break

            await async_sleep(randint(*SLEEP_AFTER_QUEST))

        if (
                "generate_gas_report" not in completed_quests and
                GENERATE_REPORT["after_quests"] and
                await self.wallet.db.get_twitter_token_wallets_left(self.twitter.twitter_token) <= 1
        ):
            await self.generate_report()

        return True


    async def _verify_tweet(self, twitter_link: str, quest_name: str):
        await self.browser.verify_twitter_post(twitter_link, quest_name)
        started = time()
        while True:
            post_status = await self.browser.get_status_twitter_post(quest_name)
            if post_status.get("status") == "failed":
                raise Exception(post_status["error"])
            elif post_status["status"] == "success":
                break
            elif post_status["status"] == "pending":
                pass
            else:
                raise Exception(f"Unsupported tweet status: {post_status}")
            if started + TWITTER_POST["to_wait"] > time():
                raise Exception(f'Twitter task not verified in {TWITTER_POST["to_wait"]}s')
            await async_sleep(2)


    async def generate_report(self):
        report_status = await self.browser.get_report_status()
        if report_status["status"] == "generated":
            self.log_message(f"Gas report already generated")
            await self.wallet.db.append_report(
                encoded_pk=self.wallet.encoded_pk,
                text=f"gas report already generated",
                success=True
            )
            return True

        elif report_status.get("message") == "Please generate gas report before fetching.":
            await self.browser.generate_report()

        elif report_status.get("error"):
            raise CustomError(f'Failed to generate gas report: {report_status["error"]}')

        if not GENERATE_REPORT["to_wait"]:
            self.log_message(f"Requested generating report")
            await self.wallet.db.append_report(
                encoded_pk=self.wallet.encoded_pk,
                text=f"requested generating report",
                success=True
            )
            return True

        i = 0
        while True:
            report_status = await self.browser.get_report_status()
            if report_status["status"] not in ["pending", "generating"]:
                break

            if i % 5 == 0:
                self.log_message(f"Waiting for creating report. Position <white>{report_status['user_position']}</white>")

            i += 1
            await async_sleep(5)

        if report_status["status"] != "generated":
            raise CustomError(f'Unsupported gas report status: {report_status}')

        self.log_message(f"Gas report generated")
        await self.wallet.db.append_report(
            encoded_pk=self.wallet.encoded_pk,
            text=f"gas report generated",
            success=True
        )
        return True


    async def link_wallet(self, secondary: bool = False):
        typed_data = {
            "domain": {"name": "ETHGas Wallet Verification", "version": "1", "chainId": 1, "verifyingContract": "0x0000000000000000000000000000000000000000"},
            "message": {
                "message": "By connecting your wallet, you agree to ETHGas's Gasless Future Community Program Rules, Terms of Service and consent to the Privacy Policy.",
                "wallet": self.wallet.address.lower(),
                "nonce": "0x" + urandom(32).hex()
            },
            "primaryType": "VerifyWallet",
            "types": {
                "EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                                 {"name": "chainId", "type": "uint256"}, {"name": "verifyingContract", "type": "address"}],
                "VerifyWallet": [{"name": "message", "type": "string"}, {"name": "wallet", "type": "address"},
                                 {"name": "nonce", "type": "string"}]
            }
        }
        signature = self.wallet.sign_message(typed_data=typed_data)
        await self.browser.link_wallet(signature=signature, nonce=typed_data["message"]["nonce"], secondary=secondary)


    def log_message(
            self,
            text: str,
            smile: str = "•",
            level: str = "DEBUG",
            colors: bool = True
    ):
        label = f"<white>{self.wallet.address}</white>" if colors else self.wallet.address
        logger.opt(colors=colors).log(level.upper(), f'[{smile}] {label} | {text}')
