"""Offline detection tests. No network, no DB. Run: .venv/bin/python -m pytest tests"""

from app.scraper.detect import (
    FollowFresh,
    MediaFresh,
    ProfileFresh,
    confirm_deletions,
    following_events,
    format_count,
    is_out_of_window,
    media_events,
    profile_events,
    status_events,
    valid_code,
    valid_handle,
    valid_pk,
)

# validators
assert valid_pk("123_456") and valid_pk("789") and not valid_pk("../x")
assert valid_code("AbC-12_") and not valid_code("p/../../etc")
assert valid_handle("diamond_house.mumbai") and not valid_handle("HAS SPACE!")
assert format_count(999) == "999" and format_count(128000) == "128K"
assert format_count(2100000) == "2.1M" and format_count(-5) == "—"

# profile: baseline silent. Bio is NOT tracked (admin request) — only a real
# photo-asset change alerts, and only when both IDs extract cleanly.
f = ProfileFresh(username="u", bio="new bio", pic_url="pic2", followers=100, following=10)
assert profile_events(None, f, "active") == []
# Photo changes are decided by the caller's avatar-hash gate now, so this
# helper must stay a no-op and never invent a profile event on its own.
assert profile_events({"bio": "old bio", "pic_url": "pic1"}, f, "active") == []
assert profile_events({"bio": "new bio", "pic_url": "pic2"}, f, "active") == []
assert profile_events({"bio": "old bio", "pic_url": "pic2"}, f, "active") == []  # bio-only: silent
assert profile_events({"bio": "x", "pic_url": ""}, f, "active") == []  # unloadable pic: silent

# status transitions
assert status_events("active", ProfileFresh(username="u", is_private=True))[0].detail == "Account turned private"
assert status_events("private", ProfileFresh(username="u"))[0].detail == "Account turned public again"
assert status_events("active", ProfileFresh(username="u")) == []

# media: baseline silent; then 1 post + 1 reel + 1 story alert
old = [MediaFresh(pk="1_1", kind="post", code="AAAA", taken_at=1000)]
evs, ups, missing, pruned = media_events({"1_1": {"kind": "post", "taken_at": 1000}}, old, True, 2000)
assert evs == [] and missing == []
fresh = old + [MediaFresh(pk="2_2", kind="post", code="BBBB"), MediaFresh(pk="3_3", kind="reel", code="CCCC"),
               MediaFresh(pk="4_4", kind="story", taken_at=1990)]
evs, ups, missing, pruned = media_events({"1_1": {"kind": "post", "taken_at": 1000}}, fresh, False, 2000)
assert [e.type for e in evs] == ["New post", "New reel", "New story"], [e.type for e in evs]
assert missing == [] and pruned == []

# delete grace: first miss silent, second miss confirms
prev = {"9_9": {"kind": "post", "miss_count": 0, "deleted": False, "taken_at": 500}}
assert confirm_deletions(prev, ["9_9"]) == []
prev2 = {"9_9": {"kind": "post", "miss_count": 1, "deleted": False, "taken_at": 500}}
assert confirm_deletions(prev2, ["9_9"]) != []
prev3 = {"9_9": {"kind": "story", "miss_count": 5, "deleted": False, "taken_at": 100}}
assert confirm_deletions(prev3, ["9_9"]) == []  # stories never raise Deleted

# story prune after TTL
evs, ups, missing, pruned = media_events(
    {"7_7": {"kind": "story", "taken_at": 100}}, [], False, 100 + 27 * 3600)
assert pruned == ["7_7"] and missing == ["7_7"]

# following: baseline silent, then add + remove (identity is the HANDLE —
# numeric pks differ between API and page paths, so they must never diff)
assert following_events({}, [FollowFresh(pk="1", username="a")], False) == []
evs = following_events({"a": "a", "b": "b"}, [FollowFresh(pk="2", username="b"), FollowFresh(pk="3", username="c")], True)
kinds = sorted((e.type, e.detail) for e in evs)
assert kinds == [("Following change", "Followed · c"), ("Following change", "Unfollowed · a")], kinds
evs = following_events({"a": "a"}, [FollowFresh(pk="9", username="BAD NAME!")], True)
assert len(evs) == 1 and evs[0].detail == "Unfollowed · a", evs  # bad handle skipped, real removal kept
assert following_events({}, [FollowFresh(pk="9", username="BAD NAME!")], True) == []
# newcomer DP rides along when the fetcher captured one
evs = following_events({"b": "b"}, [FollowFresh(pk="2", username="b"),
                                    FollowFresh(pk="3", username="c", pic_url="http://pic/c.jpg")], True)
assert [e.pic_url for e in evs if e.detail.startswith("Followed")] == ["http://pic/c.jpg"]
# same person, different numeric pk (API vs page path): no phantom diff
evs = following_events({"c": "C"}, [FollowFresh(pk="999", username="c")], True)
assert evs == []

# out-of-window: old tracked post sliding past fetched pages is not a miss
assert is_out_of_window(500, 1000) is True
assert is_out_of_window(1500, 1000) is False
assert is_out_of_window(0, 0) is False

print("DETECT TESTS PASSED")
