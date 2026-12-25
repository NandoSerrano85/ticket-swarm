import json

from tests.helper import NOW, Case


class Payment(Case):
    def test_nobody_but_the_service_can_say_that_an_invoice_is_paid(self):
        body = json.dumps({"id": "e9", "invoice": 1, "cents": 5000}).encode()
        for signature in ("", str(NOW), f"{NOW},", f"{NOW},{'0' * 64}", f",{'0' * 64}"):
            with self.subTest(signature):
                self.assertEqual(self.ask("POST", "/paid", body=body, signature=signature)[0], 403)
        self.assertEqual(self.all("SELECT sum(paid) FROM invoices"), [(0,)])
