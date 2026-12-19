from django.shortcuts import render


def home(request):
    return render(request, "home.html")


def privacy(request):
    return render(request, "legal.html", {"title": "Datenschutzerklärung", "text": request.tenant.privacy_policy})


def imprint(request):
    return render(request, "legal.html", {"title": "Impressum", "text": request.tenant.imprint})
