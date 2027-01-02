import re

from django.db import migrations

# A copy of models.without_trackers() as it was then: a migration must not change when the code does
TRACKERS = re.compile(r"(utm_\w+|fbclid|igsh(id)?|gclid|gbraid|wbraid|_gl|_ga|msclkid|ttclid|twclid|mc_[ce]id)(=|$)")


def without_trackers(url):
    address, hash_sign, fragment = url.partition("#")
    page, _, query = address.partition("?")
    kept = "&".join(part for part in query.split("&") if not TRACKERS.match(part))
    return page + (f"?{kept}" if kept else "") + hash_sign + fragment


def clean_links(apps, schema_editor):
    Concert = apps.get_model("concerts", "Concert")
    for concert in Concert.objects.filter(ticket_url__contains="?"):
        concert.ticket_url = without_trackers(concert.ticket_url)
        concert.save(update_fields=["ticket_url"])


class Migration(migrations.Migration):
    dependencies = [("concerts", "0021_one_off_venue")]

    operations = [migrations.RunPython(clean_links, migrations.RunPython.noop)]
