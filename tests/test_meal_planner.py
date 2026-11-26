import tempfile
import unittest
from pathlib import Path
import app as cookbook

# Exercise planner routes against an isolated temporary database, not user data.
class MealPlannerTests(unittest.TestCase):
   def setUp(self):
       self.directory = tempfile.TemporaryDirectory()
       self.old_database = cookbook.DATABASE
       cookbook.DATABASE = str(Path(self.directory.name) / 'test.db')
       cookbook.app.config['TESTING'] = True
       cookbook.init_db()
       with cookbook.get_db() as db:
           db.execute("INSERT INTO users VALUES (1, 'one', 'one@example.com', 'unused')")
           db.execute("INSERT INTO users VALUES (2, 'two', 'two@example.com', 'unused')")
           db.execute("INSERT INTO recipes (title, instructions) VALUES ('Test soup', 'Boil water.')")
           db.execute("INSERT INTO recipes (title, instructions) VALUES ('Test salad', 'Mix vegetables.')")
       self.client = cookbook.app.test_client()

   def tearDown(self):
       # Restore module-level configuration before removing the temporary DB.
       cookbook.DATABASE = self.old_database
       self.directory.cleanup()

   def login(self, user=1):
       # Populate Flask-Login's session directly to keep tests focused on planner behavior.
       with self.client.session_transaction() as session:
           session['_user_id'] = str(user)
           session['_fresh'] = True

   def save(self, **overrides):
       # Provide a valid baseline request while letting each test vary one field.
       values = dict(week='2026-10-19', meal_date='2026-10-19', meal_type='Dinner', recipe_id='1')
       values.update(overrides)
       return self.client.post('/meal-planner', data=values, follow_redirects=True)

   def test_requires_login(self):
       # Both planner reads and writes require an authenticated account.
       self.assertEqual(self.client.get('/meal-planner').status_code, 302)
       self.assertEqual(self.client.post('/meal-planner').status_code, 302)

   def test_add_replace_remove_and_persistence(self):
       # Saving an occupied slot replaces it, and removal deletes only that slot.
       self.login()
       self.assertEqual(self.save().status_code, 200)
       self.assertIn(b'Test soup</a>', self.client.get('/meal-planner?week=2026-10-19').data)
       self.save(recipe_id='2')
       with cookbook.get_db() as db:
           rows = db.execute('SELECT * FROM meal_plans').fetchall()
           self.assertEqual(len(rows), 1)
           self.assertEqual(rows[0]['recipe_id'], 2)
       self.save(action='remove', recipe_id='2')
       with cookbook.get_db() as db:
           self.assertEqual(db.execute('SELECT COUNT(*) FROM meal_plans').fetchone()[0], 0)

   def test_save_all_meals_for_a_day(self):
       # The day form updates all meal types and renders each selector consistently.
       self.login()
       response = self.client.post('/meal-planner', data={
           'week': '2026-10-19',
           'meal_date': '2026-10-19',
           'recipe_id_Breakfast': '1',
           'recipe_id_Lunch': '2',
           'recipe_id_Dinner': '',
       }, follow_redirects=True)
       self.assertEqual(response.status_code, 200)
       with cookbook.get_db() as db:
           rows = db.execute(
               'SELECT meal_type, recipe_id FROM meal_plans WHERE meal_date = ? ORDER BY meal_type',
               ('2026-10-19',)
           ).fetchall()
       self.assertEqual([(row['meal_type'], row['recipe_id']) for row in rows], [
           ('Breakfast', 1),
           ('Lunch', 2),
       ])
       self.assertEqual(response.data.count(b'>Save</button>'), 7)
       self.assertIn(b'id="meal-2026-10-19-Breakfast"', response.data)
       self.assertIn(b'id="meal-2026-10-19-Lunch"', response.data)
       self.assertIn(b'id="meal-2026-10-19-Dinner"', response.data)
       self.assertIn(b'Test soup</a>', response.data)
       self.assertIn(b'Test salad</a>', response.data)

       changed_day = self.client.post('/meal-planner', data={
           'week': '2026-10-19',
           'meal_date': '2026-10-19',
           'recipe_id_Breakfast': '2',
           'recipe_id_Lunch': '',
           'recipe_id_Dinner': '1',
       }, follow_redirects=True)
       self.assertEqual(changed_day.status_code, 200)
       with cookbook.get_db() as db:
           rows = db.execute(
               'SELECT meal_type, recipe_id FROM meal_plans WHERE meal_date = ? ORDER BY meal_type',
               ('2026-10-19',)
           ).fetchall()
       self.assertEqual([(row['meal_type'], row['recipe_id']) for row in rows], [
           ('Breakfast', 2),
           ('Dinner', 1),
       ])

   def test_saving_empty_day_keeps_meal_selectors_editable(self):
       # Empty day saves clear slots without disabling selectors for future edits.
       self.login()
       response = self.client.post('/meal-planner', data={
           'week': '2026-10-19',
           'meal_date': '2026-10-20',
           'recipe_id_Breakfast': '',
           'recipe_id_Lunch': '',
           'recipe_id_Dinner': '',
       }, follow_redirects=True)
       self.assertEqual(response.status_code, 200)
       self.assertIn(b'id="meal-2026-10-20-Breakfast"', response.data)
       self.assertIn(b'id="meal-2026-10-20-Lunch"', response.data)
       self.assertIn(b'id="meal-2026-10-20-Dinner"', response.data)
       self.assertEqual(self.client.post('/meal-planner', data={
           'week': '2026-10-19',
           'meal_date': '2026-10-20',
           'recipe_id_Breakfast': '1',
           'recipe_id_Lunch': '',
           'recipe_id_Dinner': '',
       }).status_code, 302)

   def test_users_and_weeks_are_isolated(self):
       # Plans must not leak between either different weeks or different users.
       self.login()
       self.save()
       self.assertNotIn(b'Test soup</a>', self.client.get('/meal-planner?week=2026-10-26').data)
       self.login(2)
       self.assertNotIn(b'Test soup</a>', self.client.get('/meal-planner?week=2026-10-19').data)
       self.save(action='remove')
       with cookbook.get_db() as db:
           self.assertEqual(db.execute('SELECT COUNT(*) FROM meal_plans').fetchone()[0], 1)

   def test_invalid_input(self):
       # Reject invalid week dates, out-of-week slots, meal types, and recipe IDs.
       self.login()
       for values in [dict(week='invalid'), dict(meal_date='2026-11-01'), 
       dict(meal_type='invalid'), dict(recipe_id='999'), dict(recipe_id='invalid')]:
           self.assertEqual(self.save(**values).status_code, 400)

   def test_empty_state_and_existing_pages(self):
       # Keep empty planner content and existing account/recipe pages renderable.
       self.login()
       for path in ['/', '/login', '/register', '/recipe/1', '/meal-planner']:
           self.assertEqual(self.client.get(path).status_code, 200, path)
       self.assertEqual(self.client.get('/saved').status_code, 404)
       with cookbook.get_db() as db:
           db.execute('DELETE FROM recipes')
       self.assertIn(b'No recipes are available yet', self.client.get('/meal-planner').data)

   def test_home_browse_and_search_pages(self):
       # Verify the main discovery pages and the combination of search filters.
       home = self.client.get('/')
       self.assertEqual(home.status_code, 200)
       for label in [b'MUNCH.', b'Meal Planner', b'Browse Recipes', b'Search &amp; Filter',
                     b'href="/login"', b'href="/register"']:
           self.assertIn(label, home.data)

       with cookbook.get_db() as db:
           db.execute(
               "UPDATE recipes SET category = 'Dinner', cook_time = 20, difficulty = 'Easy' WHERE recipe_id = 1"
           )
           db.execute(
               "UPDATE recipes SET category = 'Lunch', cook_time = 45, difficulty = 'Medium' WHERE recipe_id = 2"
           )
           db.execute("INSERT INTO ingredients (name) VALUES ('Tomato')")
           db.execute(
               "INSERT INTO recipe_ingredients (recipe_id, ingredient_id, quantity) VALUES (1, 1, '1 cup')"
           )

       browse = self.client.get('/recipes')
       self.assertEqual(browse.status_code, 200)
       self.assertIn(b'Test soup', browse.data)
       self.assertIn(b'Test salad', browse.data)
       self.assertIn(b'/recipe/1', browse.data)

       search = self.client.get(
           '/search?ingredient=tomato&category=Dinner&difficulty=Easy&cook_time=under30'
       )
       self.assertEqual(search.status_code, 200)
       self.assertIn(b'Test soup', search.data)
       self.assertNotIn(b'Test salad', search.data)

       no_results = self.client.get('/search?category=Breakfast')
       self.assertIn(b'No recipes match those filters', no_results.data)

   def test_recipe_actions_follow_likes_inside_stats_box(self):
       # Keep recipe actions visible in the expected order for signed-in users.
       self.login()
       response = self.client.get('/recipe/1')
       self.assertEqual(response.status_code, 200)
       html = response.data.decode()
       likes_position = html.index('Likes:')
       save_position = html.index('Save Recipe')
       copy_position = html.index('Copy Link')
       self.assertLess(likes_position, save_position)
       self.assertLess(save_position, copy_position)
       self.assertIn('class="recipe-actions"', html)
       self.assertIn('class="btn-rating">Save Recipe</button>', html)
       self.assertIn('<strong>Likes:</strong>', html)
       self.assertIn('class="btn-rating like-button" aria-label="Like recipe">👍 0</button>', html)
       self.assertIn('href="/recipes" class="back-link">← All recipes</a>', html)
       self.assertIn('class="btn-rating like-button"', html)

if __name__ == '__main__':
   # Allow this test module to run directly with Python's unittest runner.
   unittest.main()