from hall import access, rooms
from hall.bookings import Refused
from tests.helper import Case


class Rename(Case):
    def names(self):
        return [x for (x,) in self.all("SELECT name FROM rooms ORDER BY id")]

    def test_a_new_name(self):
        rooms.rename(self.con, "ann", 1, "  Loft ")
        self.assertEqual(self.names(), ["Loft", "Bar", "Boathouse"])
        rooms.rename(self.con, "ann", 1, "x" * 40)

    def test_names_that_are_refused(self):
        for x in ("", "   ", "x" * 41):
            with self.assertRaises(Refused):
                rooms.rename(self.con, "ann", 1, x)
        self.assertEqual(self.names()[0], "Attic")

    def test_a_name_that_is_taken(self):
        with self.assertRaises(Refused):
            rooms.rename(self.con, "ann", 1, "Bar")
        self.assertEqual(self.names(), ["Attic", "Bar", "Boathouse"])
        rooms.rename(self.con, "ann", 1, "Boathouse")  # another club has it

    def test_only_an_admin(self):
        for token in ("ben", None):
            with self.assertRaises(access.Denied):
                rooms.rename(self.con, token, 1, "Loft")
        self.assertEqual(self.names()[0], "Attic")

    def test_a_room_of_another_club(self):
        with self.assertRaises(Refused):
            rooms.rename(self.con, "rob", 1, "Loft")
        self.assertEqual(self.names()[0], "Attic")
