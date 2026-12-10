from django.core.validators import MaxLengthValidator
from django.db import models


class Todo(models.Model):
    task = models.TextField(max_length=500, validators=[MaxLengthValidator(500)])
    completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.task
