from aletheore.council.housekeeping import remove_room_files


def test_remove_room_files_guards_empty_and_nul_room_id(tmp_path):
    assert remove_room_files(tmp_path, "") == 0
    assert remove_room_files(tmp_path, "room\x00bad") == 0
