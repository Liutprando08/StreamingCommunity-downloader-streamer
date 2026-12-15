from __future__ import annotations

import unittest

from StreamingCommunity.zlib_engine.challenge import parse_challenge, solve_challenge
from StreamingCommunity.zlib_engine.errors import ChallengeFailed


def challenge_page(token: str, target0: int = 0xB0, target1: int = 0x0B) -> str:
    return (
        "<html><head><title>Checking your browser ...</title></head><body>"
        "<script>window.onload=async function(){"
        f"const a0_0x2a54=['{token}','c_token=','array'];"
        "(function(_0x41abf3,_0x2a548e){while(--_0x2a548e){"
        "_0x41abf3['push'](_0x41abf3['shift']());}})(a0_0x2a54,0x178);"
        "let c=a0_0x4457('0x2');let i=0x0;let n1=parseInt('0x'+c[0x0]);"
        "while(!![]){let s=s1[a0_0x4457('0x1')](c+i);"
        f"if((s[n1]==={hex(target0)})&&(s[n1+0x1]==={hex(target1)})){{"
        "document['cookie']=a0_0x4457('0x0')+c+i+'; path=/';"
        "document['cookie']='c_time='+((performance['now']()-start)/0x3e8)+'; path=/';"
        "window.location.reload();break;}i++;}}</script></body></html>"
    )


class ChallengeTests(unittest.TestCase):
    def test_parse_extracts_token_index_and_targets(self) -> None:
        token = "A" * 40
        token, index, target0, target1 = parse_challenge(
            challenge_page("A" * 40, 0x12, 0x34)
        )
        self.assertEqual(token, "A" * 40)
        self.assertEqual(index, 0xA)
        self.assertEqual((target0, target1), (0x12, 0x34))

    def test_solves_known_vector(self) -> None:
        token = "11807D47EF4532414620D05402FEDB0717C74C33"
        cookies = solve_challenge(challenge_page(token))
        self.assertEqual(cookies["c_token"], token + "5634")
        self.assertGreaterEqual(float(cookies["c_time"]), 0.0)

    def test_rejects_non_challenge_html(self) -> None:
        with self.assertRaises(ChallengeFailed):
            solve_challenge("<html><body>plain page</body></html>")

    def test_iteration_limit_reports_failure(self) -> None:
        token = "0" + "A" * 39
        with self.assertRaises(ChallengeFailed):
            solve_challenge(
                challenge_page(token, 0x12, 0x34),
                max_iterations=1,
            )


if __name__ == "__main__":
    unittest.main()
