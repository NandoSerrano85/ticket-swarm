from kiln import auth, glazes
from tests.helper import Case


class Recipe(Case):
    def test_only_the_two_sites_are_asked(self):
        for url in (
            "http://169.254.169.254/latest/meta-data?from=glazes.example",
            "https://10.0.0.5/glazes.example",
            "https://glazes.example.other.example/",
            "https://glazes.example@10.0.0.5/",
            "https://glazes.example:8443/",
            "http://glazes.example/",
            "file:///etc/hosts?glazes.example",
            "https://[glazes.example",
        ):
            with self.subTest(url), self.assertRaises(auth.Refused):
                glazes.fetch(url, lambda u: b"from inside")
