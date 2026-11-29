from django.contrib import admin

from apps.roster.models import ClassRole, Classroom, Department, Membership, Student

admin.site.register([Classroom, ClassRole, Department, Membership, Student])
