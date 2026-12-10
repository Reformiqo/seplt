# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

import unittest

from frappe.utils import getdate

from seplt.crm.utils import DOMESTIC, EXPORT, PartyResolver, Tally, channel_group, ratio


class TestTally(unittest.TestCase):
	def setUp(self):
		self.tally = Tally([("b_0", "2026-12-07", "2026-12-07"), ("b_1", "2026-12-08", "2026-12-13")])

	def test_buckets_and_markets(self):
		self.tally.add("interactions", "2026-12-07", DOMESTIC)
		self.tally.add("interactions", "2026-12-09", EXPORT, 2)
		self.tally.add("interactions", "2026-12-20", DOMESTIC)  # outside every bucket
		self.assertEqual(self.tally.get("interactions"), 3)
		self.assertEqual(self.tally.get("interactions", "b_1"), 2)
		self.assertEqual(self.tally.get("interactions", market=DOMESTIC), 1)

	def test_market_filter(self):
		tally = Tally([("day", "2026-12-07", "2026-12-07")], market=EXPORT)
		tally.add("leads", "2026-12-07", DOMESTIC)
		tally.add("leads", "2026-12-07", EXPORT)
		self.assertEqual(tally.get("leads"), 1)

	def test_distinct_members_union(self):
		party = ("Lead", "CRM-LEAD-0001")
		self.tally.add_member("contacted", "2026-12-07", DOMESTIC, party)
		self.tally.add_member("contacted", "2026-12-09", DOMESTIC, party)
		self.assertEqual(self.tally.get("contacted", "b_0"), 1)
		self.assertEqual(self.tally.get("contacted"), 1)


class TestHelpers(unittest.TestCase):
	def test_channel_group(self):
		self.assertEqual(channel_group("Call - Not Answered"), "Calls")
		self.assertEqual(channel_group("WhatsApp"), "Messages")
		self.assertEqual(channel_group("Personal Visit"), "Meetings & Visits")
		self.assertEqual(channel_group("Sample Feedback"), "Samples")
		self.assertEqual(channel_group("Email - Sent"), "Email & Documents")
		self.assertEqual(channel_group(None), "Other")

	def test_ratio(self):
		self.assertEqual(ratio(1, 4), 25.0)
		self.assertEqual(ratio(1, 0), 0.0)

	def test_market_of(self):
		resolver = PartyResolver.__new__(PartyResolver)
		resolver.export_territories = {"Export", "Kenya"}
		self.assertEqual(resolver.market_of("Kenya"), EXPORT)
		self.assertEqual(resolver.market_of("India"), DOMESTIC)
		self.assertEqual(resolver.market_of(None, "Germany"), EXPORT)
		self.assertEqual(resolver.market_of(None, "India"), DOMESTIC)
		self.assertEqual(getdate("2026-12-07").weekday(), 0)
