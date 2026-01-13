import django_filters
from django_filters.rest_framework import filters

# from .models import


# class invitation(django_filters.FilterSet):
#     s_time = filters.CharFilter(field_name='date_time', lookup_expr='gte')
#     s_browse = filters.CharFilter(field_name='Browse', lookup_expr='gte')
#
#     class Meta:
#         model = Invitation
#         fields = ['id', 'date_time', 'title', 's_time', 'user_id', 's_browse', 'type_id', 'label_id', 'invitation_id']
