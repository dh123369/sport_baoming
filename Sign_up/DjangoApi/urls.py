from django.contrib import admin
from django.urls import path,include
# from Sign_up.trunk import views
urlpatterns = [
    # path('admin/', admin.site.urls),
    # path('index/',views.index),
    path('',include('trunk.urls'))
]
