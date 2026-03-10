from django.contrib import admin

# Register your models here.
from .models import UserInfo,Event,EventCategory,EventPersonRule,EventGroup

admin.site.register([UserInfo,Event,EventCategory,EventPersonRule,EventGroup])