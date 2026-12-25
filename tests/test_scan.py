from unicodedata import normalize

from pipeline.scan import blob_at, load_registry, scan


def paths(entries):
    return [(e.path, e.branch, e.merged) for e in entries]


def test_main_entry(git_repo):
    git_repo.commit("첫 모델", {"blender/방.blend": "1"})
    git_repo.commit("고침", {"blender/방.blend": "2"})
    entries, events = scan(git_repo.path)
    assert paths(entries) == [("blender/방.blend", "main", True)]
    v = entries[0].versions
    assert [(x.subject, x.date) for x in v] == [("고침", "2026-01-02"), ("첫 모델", "2026-01-01")]
    assert v[0].blob == git_repo.blob("blender/방.blend")
    assert [(e.action, e.prev_blob) for e in events] == [("수정", v[1].blob), ("추가", None)]


def test_unmerged_branch(git_repo):
    git_repo.commit("첫", {"a.blend": "1"})
    git_repo.commit("새 층", {"b.blend": "b"}, branch="feature", create=True)
    entries, events = scan(git_repo.path)
    assert paths(entries) == [("a.blend", "main", True), ("b.blend", "feature", False)]
    assert [(e.path, e.branch) for e in events] == [("b.blend", "feature"), ("a.blend", "main")]


def test_branch_with_different_version(git_repo):
    git_repo.commit("첫", {"a.blend": "1"})
    git_repo.commit("브랜치에서 고침", {"a.blend": "2"}, branch="feature", create=True)
    entries, _ = scan(git_repo.path)
    assert paths(entries) == [("a.blend", "main", True), ("a.blend", "feature", False)]
    assert [v.subject for v in entries[1].versions] == ["브랜치에서 고침", "첫"]


def test_stale_branch_ignored(git_repo):
    git_repo.commit("첫", {"a.blend": "1", "b.blend": "b"})
    git_repo.commit("글만", {"x.txt": "x"}, branch="old", create=True)
    git_repo.commit("메인에서 고침", {"a.blend": "2"}, branch="main")
    assert paths(scan(git_repo.path)[0]) == [("a.blend", "main", True), ("b.blend", "main", True)]


def test_same_blob_on_branch_once(git_repo):
    git_repo.commit("첫", {"x.txt": "x"})
    git_repo.commit("브랜치", {"a.blend": "1"}, branch="feature", create=True)
    git_repo.commit("메인", {"a.blend": "1"}, branch="main")
    assert paths(scan(git_repo.path)[0]) == [("a.blend", "main", True)]


def test_squash_merged_branch_ignored(git_repo):
    git_repo.commit("첫", {"x.txt": "x"})
    git_repo.commit("브랜치", {"a.blend": "1"}, branch="feature", create=True)
    git_repo.commit("스쿼시 병합", {"a.blend": "1"}, branch="main")
    git_repo.commit("그 뒤 고침", {"a.blend": "2"})
    assert paths(scan(git_repo.path)[0]) == [("a.blend", "main", True)]


def test_merge_commit(git_repo):
    git_repo.commit("첫", {"a.blend": "1"})
    git_repo.commit("브랜치에서 고침", {"a.blend": "2"}, branch="feature", create=True)
    git_repo.commit("글", {"x.txt": "x"}, branch="main")
    git_repo.git("merge", "-q", "--no-ff", "-m", "병합", "feature")
    git_repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    entries, events = scan(git_repo.path)
    assert paths(entries) == [("a.blend", "main", True)]
    assert [v.subject for v in entries[0].versions] == ["브랜치에서 고침", "첫"]
    assert len(events) == 2


def test_rename_with_edit(git_repo):
    git_repo.commit("첫", {"blender/강의실/방.blend": "1" * 50})
    git_repo.commit("정리", {"blender/예지관/강의실/방.blend": "9" * 70}, delete=["blender/강의실/방.blend"])
    entries, events = scan(git_repo.path)
    assert [v.subject for v in entries[0].versions] == ["정리", "첫"]
    assert entries[0].versions[1].path == "blender/강의실/방.blend"
    assert [e.action for e in events] == ["수정", "추가"]


def test_pure_move_not_a_change(git_repo):
    git_repo.commit("첫", {"a/방.blend": "1"})
    git_repo.commit("이동", {"b/새이름.blend": "1"}, delete=["a/방.blend"])
    entries, events = scan(git_repo.path)
    assert [v.subject for v in entries[0].versions] == ["첫"] and entries[0].path == "b/새이름.blend"
    assert [e.subject for e in events] == ["첫"]


def test_deleted(git_repo):
    git_repo.commit("첫", {"a.blend": "1"})
    git_repo.commit("삭제", {}, delete=["a.blend"])
    entries, events = scan(git_repo.path)
    assert entries == [] and [(e.action, e.path) for e in events] == [("삭제", "a.blend"), ("추가", "a.blend")]


def test_nfd_path_matches(git_repo):
    nfd = normalize("NFD", "blender/강의실.blend")
    git_repo.commit("맥에서", {nfd: "1", "진행상황.yml": "객체:\n  - {이름: 가, 상태: 완료, 파일: blender/강의실.blend}\n"})
    path = scan(git_repo.path)[0][0].path
    assert path == nfd and normalize("NFC", path) == load_registry(git_repo.path)[0][0].file


def test_blob_at(git_repo):
    c = git_repo.commit("첫", {"텍스처/a b.png": "1"})
    assert blob_at(git_repo.path, c, "텍스처/a b.png") == git_repo.blob("텍스처/a b.png")
    assert blob_at(git_repo.path, c, "없음.png") is None and blob_at(git_repo.path, c, "텍스처") is None


def test_bad_registry_falls_back(git_repo):
    git_repo.commit("좋은 표", {"진행상황.yml": "객체:\n  - {이름: 의자, 상태: 완료}\n"})
    assert load_registry(git_repo.path)[1] is None
    git_repo.commit("나쁜 표", {"진행상황.yml": "객체:\n  - {이름: 의자, 상태: 몰라}\n"})
    items, error = load_registry(git_repo.path)
    assert [i.name for i in items] == ["의자"] and "2번째 줄" in error


def test_no_registry(git_repo):
    git_repo.commit("첫", {"a.blend": "1"})
    items, error = load_registry(git_repo.path)
    assert items == [] and "진행상황.yml" in error
