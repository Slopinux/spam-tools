//! Offline enrolment for existing one-owner SPAM repositories. The original
//! fingerprint stays pinned. Only the public root envelope goes to stdout.
#![no_std]
#![no_main]
extern crate alloc;
use alloc::vec::Vec;
use sloplibc::{errln, outln};
use spam::{
    fs, keyfile, publish,
    repo_metadata::{unhex, Role},
    repo_sign::{self, Envelope},
    repo_trust,
    repository::LocalDirectory,
};

sloplibc::entry!(trust_main);

fn trust_main(args: sloplibc::args::Args) -> i32 {
    let raw: Vec<_> = args.skip(1).collect();
    let words: Result<Vec<_>, _> = raw.iter().map(|b| core::str::from_utf8(b)).collect();
    match words.map_err(|_| "invalid argument").and_then(|words| run(&words)) {
        Ok(()) => 0,
        Err(msg) => {
            let _ = errln!("spam-trust: {}", msg);
            1
        }
    }
}

fn run(args: &[&str]) -> Result<(), &'static str> {
    let [cmd, name, dir, pin, rest @ ..] = args else {
        return Err("verify NAME DIR PIN | enrol NAME DIR PIN ROOT_KEY ROOT_PUB TARGETS_PUB");
    };
    if !matches!(*name, "core" | "dev" | "extra" | "community") {
        return Err("unknown repository");
    }
    let anchor = unhex::<32>(pin).ok_or("bad root fingerprint")?;
    let now = fs::now().map_err(|_| "clock")?;
    let mut transport = LocalDirectory::open(dir).map_err(|_| "cannot open repository")?;
    let initial = repo_trust::bootstrap(name, &anchor, &mut transport, now).map_err(|_| "untrusted anchor")?;
    let update = repo_trust::update(&initial, &mut transport, now);
    update.result.map_err(|_| "repository verification failed")?;
    let current = update.state.root();
    if *cmd == "verify" && rest.is_empty() {
        return outln!("{}", current.header.version).map_err(|_| "stdout");
    }
    let [key, new_root, new_targets] = rest else { return Err("expected three key paths") };
    if *cmd != "enrol" || current.header.version != 1 || current.header.issued > now
        || current.root.keys.len() != 1 || current.root.threshold != 1
        || current.targets.keys.len() != 1 || current.targets.threshold != 1 {
        return Err("expected initial single-maintainer repository");
    }
    let mut next = current.clone();
    for (role, path) in [(&mut next.root, new_root), (&mut next.targets, new_targets)] {
        let public = keyfile::read_public(path).map_err(|_| "invalid public key")?;
        if role.keys.contains(&public) || public == [0; 32] {
            return Err("duplicate or empty key");
        }
        role.keys.push(public);
    }
    if publish::shares_keys(&next) {
        return Err("key shared between roles");
    }
    next.header.version += 1;
    next.header.issued = now;
    // Keep expiry, all existing keys, and every threshold unchanged.
    let secret = keyfile::read_private(key, None).map_err(|_| "cannot load offline root key")?;
    if !current.root.keys.contains(&secret.public()) {
        return Err("wrong root signer");
    }
    let bytes = repo_sign::sign(&next, core::slice::from_ref(secret.bytes())).map_err(|_| "signing failed")?;
    drop(secret);
    let env = Envelope::parse(&bytes, Role::Root).map_err(|_| "invalid envelope")?;
    if !env.meets(Role::Root, &current.root) || !env.meets(Role::Root, &next.root) {
        return Err("root threshold not met");
    }
    outln!("{}", core::str::from_utf8(&bytes).map_err(|_| "invalid UTF-8")?.trim_end()).map_err(|_| "stdout")
}
