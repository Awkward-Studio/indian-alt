"""
URL routing for contacts app.
"""
from django.urls import path, include
from rest_framework.routers import SimpleRouter
from .directory_review import DirectoryReviewViewSet
from .views import BankerAnalyticsViewSet, ContactCardExtractionViewSet, ContactViewSet

router = SimpleRouter()
router.register(r'directory-review', DirectoryReviewViewSet, basename='directory-review')
router.register(r'analytics', BankerAnalyticsViewSet, basename='banker-analytics')
router.register(r'card-extractions', ContactCardExtractionViewSet, basename='contact-card-extraction')
router.register(r'', ContactViewSet, basename='contact')

urlpatterns = [
    path('', include(router.urls)),
]
