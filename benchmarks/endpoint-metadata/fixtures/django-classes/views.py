from rest_framework.generics import ListCreateAPIView, ListAPIView
from rest_framework.permissions import AllowAny, IsAdminUser, IsAuthenticatedOrReadOnly


class ItemListView(ListCreateAPIView):
    permission_classes = (IsAuthenticatedOrReadOnly,)


class PublicView(ListAPIView):
    permission_classes = (AllowAny,)


class AdminView(ListAPIView):
    permission_classes = (IsAdminUser,)
