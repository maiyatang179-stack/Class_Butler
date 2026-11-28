from django.contrib import admin

from apps.roster.models import ClassRole, Classroom, Membership, Student

admin.site.register([Classroom, ClassRole, Membership, Student])
