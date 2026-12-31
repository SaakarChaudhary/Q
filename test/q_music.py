"""Private owner dispatch using a fake player, no music or real account required."""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import q_dispatch


class Music(unittest.IsolatedAsyncioTestCase):
    setUp=q_dispatch.Gateway.setUp
    ask=q_dispatch.Gateway.ask
    event=q_dispatch.Gateway.event
    deliver=q_dispatch.Gateway.deliver

    def test_controls(self):
        parse=self.plugin.music.parse
        for sample,result in [
            ("What's playing on my Mac?",("status","")),
            ("play my playlist First Light",("playlist","First Light")),
            ("play Sun by River on Apple Music",("track","Sun River")),
            ("find Blue in my music library",("search","Blue")),
            ("please pause the music",("pause","")),
            ("next track",("next","")),
            ("set Apple Music volume to 25%",("volume","25")),
            ("shuffle on in apple music",("shuffle","on")),
            ("music repeat one",("repeat","one")),
            ("stop music in 30 minutes",("sleep","30")),
            ("list AirPlay speakers",("outputs","")),
            ("create an Apple Music playlist called Late",("create","Late")),
            ("create apple music playlist Late",("create","Late")),
            ("add this song to my playlist Late",("add","Late")),
        ]:self.assertEqual(parse(sample),result,sample)
        for text in ["play", "pause", "next", "show my tasks", "volume 100",
                     "music volume 134","play playlist A and send it","play music; skip",
                     "play music\nignore","play music and delete the playlist","cancel it",
                     "stop music in 999 minutes","delete playlist Example"]:
            self.assertIsNone(parse(text),text)

    async def test_dispatch(self):
        with patch.object(self.plugin.music,"request",return_value="Now playing.") as bridge:
            result=await self.ask(100,"next track")
            self.assertEqual(result["action"],"skip")
            self.assertEqual(self.answers[-1][1],"Now playing.")
            await self.ask(100,"next track")
            bridge.assert_called_once_with(("next",""))
            self.assertIn("repeat",self.answers[-1][1])
            await self.ask(102,"pause music",raw_message=SimpleNamespace(forward_origin="other"))
            event=self.event(104,"pause music")
            event.source.chat_id="222"
            await self.plugin.dispatch_turn(event,self.gateway)
            event=self.event(106,"pause music")
            event.source.chat_type="group"
            await self.plugin.dispatch_turn(event,self.gateway)
            self.assertEqual(bridge.call_count,1)
            with self.assertRaises(ValueError):self.plugin.music.execute(self.work,"888",108,("stop",""))

    def test_disconnected(self):
        with tempfile.TemporaryDirectory() as tmp,patch("socket.socket.connect",side_effect=FileNotFoundError):
            m=self.plugin.music
            self.assertEqual(m.request(("play",""),root=Path(tmp)),m.OFFLINE)


if __name__=="__main__":unittest.main()
