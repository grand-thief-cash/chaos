#!/usr/bin/env python3
"""Create only the Leto database and schema-scoped roles on the DB host.

Run on 142. Credentials: LETO_DB_HOST_PASSWORD; server-side sudo/peer auth.
Production role passwords remain in a mode-0600 file on the database host.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import shlex
from urllib.parse import quote
import paramiko


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--host',default='192.168.31.35')
    parser.add_argument('--user',default='machine')
    parser.add_argument('--known-hosts',required=True)
    parser.add_argument('--output',required=True,help='private dev database env file')
    args=parser.parse_args()
    password=os.environ['LETO_DB_HOST_PASSWORD']
    ssh=paramiko.SSHClient();ssh.load_host_keys(args.known_hosts);ssh.set_missing_host_key_policy(paramiko.RejectPolicy())
    ssh.connect(args.host,username=args.user,password=password,timeout=10)
    remote=f'/home/{args.user}/.local/share/leto'
    def command(cmd):
        _,out,err=ssh.exec_command(cmd,timeout=30)
        code=out.channel.recv_exit_status()
        if code: raise RuntimeError('database host command failed; credential-bearing output suppressed')
        return out.read().decode()
    def psql(database,statement):
        stdin,out,err=ssh.exec_command("sudo -S -p '' -u postgres psql -X -v ON_ERROR_STOP=1 -q -d "+shlex.quote(database),timeout=30)
        stdin.write(password+'\n'+statement+'\n');stdin.channel.shutdown_write()
        if out.channel.recv_exit_status()!=0: raise RuntimeError('Leto database provisioning failed; credential-bearing output suppressed')
        return out.read().decode()
    try:
        command('umask 077; mkdir -p '+shlex.quote(remote))
        with ssh.open_sftp() as sftp:
            try:
                with sftp.open(remote+'/database-secrets.json') as f: values=json.loads(f.read())
            except FileNotFoundError:
                values={role:secrets.token_urlsafe(32) for role in ['leto_dev','leto_prod','leto_dev_migrator','leto_prod_migrator']}
                with sftp.open(remote+'/database-secrets.json','w') as f: f.write(json.dumps(values))
                sftp.chmod(remote+'/database-secrets.json',0o600)
        # Passwords are generated URL-safe strings; never interpolated from user input.
        statements=["DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='leto_owner') THEN CREATE ROLE leto_owner NOLOGIN; END IF; END $$;"]
        for role,value in values.items():
            if role not in {'leto_dev','leto_prod','leto_dev_migrator','leto_prod_migrator'}: raise RuntimeError('unexpected role')
            if not all(c.isalnum() or c in '_-' for c in value): raise RuntimeError('invalid generated secret')
            statements.append(f"DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='{role}') THEN CREATE ROLE {role} LOGIN PASSWORD '{value}' NOSUPERUSER NOCREATEDB NOCREATEROLE; END IF; END $$;")
        psql('postgres','\n'.join(statements))
        exists=psql('postgres',"SELECT datname FROM pg_database WHERE datname='leto';")
        if 'leto' not in exists: psql('postgres','CREATE DATABASE leto OWNER leto_owner;')
        statements=['REVOKE ALL ON DATABASE leto FROM PUBLIC;', 'REVOKE CREATE ON SCHEMA public FROM PUBLIC;']
        for env in ['dev','prod']:
            schema='leto_'+env; migrator=schema+'_migrator'
            statements += [f'GRANT CONNECT ON DATABASE leto TO {schema},{migrator};',
              f'CREATE SCHEMA IF NOT EXISTS {schema} AUTHORIZATION {migrator};',
              f'REVOKE ALL ON SCHEMA {schema} FROM PUBLIC;',f'GRANT USAGE ON SCHEMA {schema} TO {schema};',
              f'ALTER ROLE {schema} IN DATABASE leto SET search_path TO {schema},pg_catalog;',
              f'ALTER DEFAULT PRIVILEGES FOR ROLE {migrator} IN SCHEMA {schema} GRANT SELECT,INSERT,UPDATE,DELETE ON TABLES TO {schema};',
              f'ALTER DEFAULT PRIVILEGES FOR ROLE {migrator} IN SCHEMA {schema} GRANT USAGE,SELECT ON SEQUENCES TO {schema};']
        psql('leto','\n'.join(statements))
        output=Path(args.output);output.parent.mkdir(parents=True,exist_ok=True)
        text='\n'.join(f'{name}=postgresql://{role}:{quote(values[role])}@{args.host}:5432/leto'
                       for name,role in [('LETO_DATABASE_URL','leto_dev'),('LETO_MIGRATION_DATABASE_URL','leto_dev_migrator')])+'\n'
        output.write_text(text);output.chmod(0o600)
        print('Created leto database, isolated dev/prod schemas and roles; dev DSNs saved privately.')
    finally: ssh.close()


if __name__=='__main__': main()
