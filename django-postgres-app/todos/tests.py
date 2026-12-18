from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .forms import TodoForm
from .models import Todo


class TodoFormTests(SimpleTestCase):
    def test_accepts_tasks_up_to_500_characters(self):
        for length in (1, 500):
            with self.subTest(length=length):
                task = "a" * length
                form = TodoForm(data={"task": task})
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data["task"], task)

    def test_rejects_tasks_longer_than_500_characters(self):
        for length in (501, 100_000):
            with self.subTest(length=length):
                form = TodoForm(data={"task": "a" * length})
                self.assertFalse(form.is_valid())
                self.assertEqual(form.errors.as_data()["task"][0].code, "max_length")

    def test_exposes_the_limit_to_the_browser(self):
        form = TodoForm()
        self.assertEqual(form.fields["task"].max_length, 500)
        self.assertIn('maxlength="500"', str(form["task"]))

    def test_strips_surrounding_whitespace_before_validating_length(self):
        task = "a" * 500
        form = TodoForm(data={"task": f" {task} "})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["task"], task)

    def test_rejects_blank_tasks(self):
        for task in ("", "   "):
            with self.subTest(task=task):
                form = TodoForm(data={"task": task})
                self.assertFalse(form.is_valid())
                self.assertEqual(form.errors.as_data()["task"][0].code, "required")


class TodoModelTests(SimpleTestCase):
    def test_accepts_500_character_tasks(self):
        Todo(task="a" * 500).full_clean()

    def test_rejects_tasks_longer_than_500_characters(self):
        for length in (501, 100_000):
            with self.subTest(length=length):
                with self.assertRaises(ValidationError) as error:
                    Todo(task="a" * length).full_clean()
                self.assertEqual(
                    error.exception.error_dict["task"][0].code, "max_length"
                )

    def test_counts_characters_rather_than_utf8_bytes(self):
        Todo(task="\u00e9" * 500).full_clean()
        with self.assertRaises(ValidationError):
            Todo(task="\u00e9" * 501).full_clean()


class AddTodoTests(TestCase):
    def test_saves_a_500_character_task(self):
        task = "a" * 500
        response = self.client.post(reverse("todos:add"), {"task": task})
        self.assertRedirects(response, reverse("todos:index"))
        self.assertEqual(Todo.objects.get().task, task)

    def test_rejects_oversized_tasks_without_saving_or_truncating(self):
        for length in (501, 100_000):
            with self.subTest(length=length):
                response = self.client.post(
                    reverse("todos:add"), {"task": "a" * length}, follow=True
                )
                self.assertEqual(response.status_code, 200)
                self.assertFalse(Todo.objects.exists())
                errors = [str(message) for message in get_messages(response.wsgi_request)]
                self.assertEqual(
                    errors,
                    [
                        "Ensure this value has at most 500 characters "
                        f"(it has {length})."
                    ],
                )

    def test_blank_tasks_keep_the_existing_error_message(self):
        response = self.client.post(reverse("todos:add"), {"task": " "}, follow=True)
        self.assertFalse(Todo.objects.exists())
        self.assertContains(response, "Please enter a task.")
