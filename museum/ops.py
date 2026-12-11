"""提供授权管理员的维护命令。"""
import click
from flask.cli import with_appcontext
from .models import User, db

@click.command("grant-review")
@click.argument("handle")
@with_appcontext
def grant_review(handle):
    """向已有账户授予人工复审权限。"""
    user=User.query.filter_by(handle=handle).first()
    if not user or user.role=="museum":
        raise click.ClickException("Unknown or reserved account")
    user.role="moderator"
    db.session.commit()
    click.echo("Reviewer role granted.")
