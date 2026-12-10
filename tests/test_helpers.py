import unittest
from sofascore_bot import incident_key, incident_message, score_text

class BotHelperTests(unittest.TestCase):
    def test_score_text(self):
        self.assertEqual(score_text({"homeScore":{"current":2},"awayScore":{"current":1}}), "2 - 1")
    def test_incident_key_is_stable(self):
        item = {"incidentType":"goal","time":42,"isHome":True}
        self.assertEqual(incident_key(item), incident_key(dict(item)))
    def test_goal_message(self):
        event = {"id":123,"homeTeam":{"name":"Home"},"awayTeam":{"name":"Away"},"homeScore":{"current":1},"awayScore":{"current":0}}
        message = incident_message(event, {"incidentType":"goal","time":42,"isHome":True,"player":{"name":"Player"}})
        self.assertIn("گل", message)
        self.assertIn("Player", message)

if __name__ == "__main__": unittest.main()
