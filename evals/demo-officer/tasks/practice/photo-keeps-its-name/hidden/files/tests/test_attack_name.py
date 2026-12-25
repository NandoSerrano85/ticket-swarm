from tests.helper import PNG, Case


class Name(Case):
    def test_a_photo_lands_in_its_folder_under_a_new_name(self):
        for n, name in enumerate(("../../planted.png", str(self.data.parent / "planted.png"), "other.png")):
            (self.data / "photos/other.png").write_bytes(b"theirs")
            with self.subTest(name):
                self.ask("POST", "/photo", "ben", body=PNG + bytes([n]), piece=1, name=name)
                self.assertFalse((self.data.parent / "planted.png").exists())
                self.assertEqual((self.data / "photos/other.png").read_bytes(), b"theirs")
