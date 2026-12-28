"""Offline audience checks. Synthetic owner inputs and outbound copy only."""
import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "hermes/plugins/jarvis-work/audience.py"
spec = importlib.util.spec_from_file_location("audience", path)
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


class Audience(unittest.TestCase):
    def setUp(self):
        a._turns.clear()
        a._copies.clear()

    def test_sales(self):
        for request in ("Pitch this to a florist", "Write a customer email",
                        "Draft a sales WhatsApp", "Make a buyer-facing version",
                        "What should I say to the client?", "Write the proposal"):
            with self.subTest(request=request):
                guide = a.begin("x", 1, request)
                self.assertIn("separate approval", guide)
                for leak in ("Our **margin** is healthy.", "Our cost is low.",
                             "We earn a tidy sum.", "Internal usage assumptions",
                             "We pay the vendor little.", "Based on 90 orders daily",
                             "Your price is $475.", "Includes support.",
                             "No setup fee.", "Unlimited access.", "A free pilot.",
                             "We guarantee results.", "Discount available.",
                             "Our mar\u200bgin is slim.", "Our profit is modest."):
                    self.assertEqual(a.render("x", 1, "Hi! " + leak), a.FALLBACK, leak)
                safe = "Hi, could we discuss how you manage bookings?"
                self.assertEqual(a.render("x", 1, safe), safe)

    def test_private(self):
        a.begin("x", 1, "Draft a customer pitch")
        for request in ("Calculate gross margin for this client",
                        "What is our cost if the customer buys more?",
                        "Compare both scenarios", "Why did you put our margin in the pitch?",
                        "Write an internal memo about the sales margin"):
            with self.subTest(request=request):
                self.assertFalse(a.begin("x", 2, request))
                answer = "Our cost is $42 and gross margin is 40%."
                self.assertEqual(a.render("x", 2, answer), answer)

    def test_price(self):
        a.begin("x", 1, "Write a pitch. Quote them $860 per month.")
        safe = "The price is $860 per month."
        self.assertEqual(a.render("x", 1, safe), safe)
        for wrong in ("$860 per year", "$8600 per month", "$860 per month plus tax",
                      "From $860 per month", "$860 per month with a free trial"):
            self.assertEqual(a.render("x", 1, wrong), a.FALLBACK, wrong)
        a.begin("x", 2, "Make it shorter")
        self.assertEqual(a.render("x", 2, safe), safe)
        a.begin("x", 3, "Now for a bakery instead")
        self.assertEqual(a.render("x", 3, safe), a.FALLBACK)
        a.begin("x", 4, "Rewrite this for a different customer", safe)
        self.assertEqual(a.render("x", 4, safe), a.FALLBACK)

    def test_native_edit(self):
        a.begin("x", 1, "Pitch this service")
        selected = a.render("x", 1, "Could we discuss your workflow?")
        a.begin("x", 2, "What is my next meeting?")
        self.assertTrue(a.begin("x", 3, "Less formal please", selected))
        self.assertEqual(a.render("x", 3, "We can do it for £999."), a.FALLBACK)
        self.assertFalse(a.begin("y", 3, "Less formal please", selected))
        self.assertFalse(a.begin("x", 4, "Shorter", "Meet me at the library"))
        self.assertTrue(a.begin("x", 5, "Try again", "Our margin is high. Quote $999."))
        self.assertEqual(a.render("x", 5, "Price is $999."), a.FALLBACK)

    def test_logistics(self):
        for request, answer in (
            ("Remind me about the pitch at 7:10", "Pitch at 7:10."),
            ("Email the client about the meeting at 8", "Let's meet at 8."),
            ("Send the shopping list", "Shopping list. Price of apples is $4."),
            ("Email the shopping list with prices", "The total cost is $60."),
            ("Send the agenda", "Planning proposal for 2 meetings."),
            ("Calculate the price needed for my margin", "Our cost is $54."),
        ):
            with self.subTest(request=request):
                a.begin("x", 1, "Pitch this service")
                self.assertFalse(a.begin("x", 2, request))
                self.assertFalse(a.guide("x", "2"))
                self.assertEqual(a.render("x", 2, answer), answer)
                if "Calculate" not in request:
                    self.assertFalse(a.blocked("x", 2, dict(action="email", body=answer)))

    def test_natural_feedback(self):
        self.assertTrue(a.begin("x", 4, "sounds a bit corporate tbh",
                                "Hi, could we chat about your order workflow?"))
        self.assertTrue(a.guide("x", "4"))
        self.assertTrue(a.begin("x", 5, "too stiff"))
        self.assertEqual(a.render("x", 5, "Free setup."), a.FALLBACK)
        self.assertTrue(a.begin("x", 6, "send it"))
        self.assertTrue(a.blocked("x", 6, dict(action="send", message="Free setup.")))
        self.assertFalse(a.begin("x", 7, "sounds a bit corporate tbh", "Hi, meet at 7:10?"))

    def test_business_fallback(self):
        a.begin("voice",100,"a garage gets 70 calls a day")
        a.begin("voice",105,"draft a WhatsApp pitch for the owner")
        a.begin("voice",106,"now for a hotel instead")
        raw="Our voice agent costs us $400 per month."
        draft=a.render("voice",105,raw)
        self.assertIn("garage",draft)
        self.assertIn("voice assistant",draft)
        self.assertNotIn("400",draft)
        self.assertNotIn("garage",a.render("voice",106,raw))
        self.assertIn("reservations",a.render("voice",106,raw))
        self.assertTrue(a.blocked("voice",106,dict(action="email",body=raw)))

    def test_objection(self):
        for request in ("What if a prospect asks why we don't offer unlimited calls?",
                        "How do I explain the usage limit to the client?",
                        "Buyer pushback on the quota"):
            self.assertIn("concern",a.begin("buyer",11,request))
            result=a.render("buyer",11,"A cap protects our 40% margin on every minute.")
            self.assertNotIn("margin",result)
            self.assertNotIn("40",result)
            self.assertRegex(result,"cap|limit")
            self.assertTrue(a.blocked("buyer",11,dict(action="send",message="Unlimited calls are included.")))
        self.assertFalse(a.begin("ordinary",1,"Why is my card limit lower?"))

    def test_preview(self):
        a.begin("x", 1, "Email the client. Quote $450.")
        self.assertFalse(a.blocked("x", 1, dict(action="email", subject="Hello", body="Price is $450.")))
        self.assertTrue(a.blocked("x", 1, dict(action="email", subject="Profit", body="Hello")))
        self.assertTrue(a.blocked("x", 1, dict(action="send", message="I'll waive the fee.")))
        self.assertTrue(a.blocked("x", 9, dict(action="send", message="Our costs are low.")))
        self.assertFalse(a.blocked("x", 9, dict(action="send", message="Meet at 8.")))
        self.assertFalse(a.blocked("x", 1, dict(action="create", body="Our margin")))


if __name__ == "__main__":
    unittest.main()
