// src/auth/LoginSignupForm.tsx
"use client";

import { useState } from "react";
import { Input } from "../components/login_ui/input";
import { Button } from "../components/login_ui/button";
import { Card, CardContent } from "../components/login_ui/card";
import { useAuth, SignupData } from "./AuthContext";

// Must match SPECIALTIES in backend/specialties.py (eHospital's values)
const SPECIALTIES = ["General Medicine", "Cardiology", "Dermatology", "Neurology", "Pediatrics"];
// eHospital's patients_registration.gender values
const GENDERS = ["Female", "Male", "Other"];

function Field({
  id, label, value, onChange, type = "text", autoComplete,
}: {
  id: string; label: string; value: string; onChange: (v: string) => void; type?: string; autoComplete?: string;
}) {
  return (
    <div className="mb-2">
      <label htmlFor={id} className="block text-sm font-medium text-gray-700">{label}</label>
      <Input
        id={id}
        type={type}
        required
        autoComplete={autoComplete}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="mt-1 w-full"
      />
    </div>
  );
}

// Combined login and signup form component
export default function LoginSignupForm() {
  const { login, signup, notice } = useAuth();

  const [isSignup, setIsSignup] = useState(false);
  const [role, setRole] = useState<"patient" | "doctor">("patient");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fname, setFname] = useState("");
  const [lname, setLname] = useState("");
  // These were read-only demo defaults, so every doctor signed up with licence
  // MD123456 and the second doctor ever registered was rejected
  const [mobile, setMobile] = useState("");
  const [city, setCity] = useState("");
  const [province, setProvince] = useState("ON");
  const [address, setAddress] = useState("");
  const [dob, setDob] = useState("");
  const [gender, setGender] = useState(GENDERS[0]);
  const [clinic, setClinic] = useState("");
  const [country, setCountry] = useState("Canada");
  const [license, setLicense] = useState("");
  const [specialization, setSpecialization] = useState(SPECIALTIES[0]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      if (isSignup) {
        // Keys are lowercase to match the backend Pydantic models
        const data: SignupData = {
          emailid: email,
          password,
          fname,
          lname,
          mobilenumber: mobile,
          city,
          province,
          ...(role === "patient"
            ? { address, dob, gender }
            : { location1: clinic, country, medical_license_number: license, specialization }),
        };
        await signup(data, role);
        if (role === "doctor") setIsSignup(false);
      } else {
        await login(email, password);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Submission error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="w-full max-w-md mx-auto mt-10 p-4 shadow-xl">
      <CardContent>
        <h2 className="text-xl font-semibold mb-4 text-blue-600">{isSignup ? "Sign Up" : "Login"}</h2>

        {notice && <p role="status" className="mb-3 rounded bg-blue-50 p-2 text-sm text-blue-800">{notice}</p>}

        <form onSubmit={handleSubmit}>
          {isSignup && (
            <>
              <Field id="fname" label="First Name" value={fname} onChange={setFname} autoComplete="given-name" />
              <Field id="lname" label="Last Name" value={lname} onChange={setLname} autoComplete="family-name" />
            </>
          )}

          <Field id="email" label="Email" type="email" value={email} onChange={setEmail} autoComplete="email" />
          <Field id="password" label={isSignup ? "Password (at least 8 characters)" : "Password"} type="password"
                 value={password} onChange={setPassword} autoComplete={isSignup ? "new-password" : "current-password"} />

          {isSignup && (
            <>
              <div className="mb-2">
                <label htmlFor="role" className="block text-sm font-medium text-gray-700">I am a</label>
                <select
                  id="role"
                  className="mt-1 block w-full rounded-md border border-gray-300 p-2 text-gray-900"
                  value={role}
                  onChange={(e) => setRole(e.target.value as "patient" | "doctor")}
                >
                  <option value="patient">Patient</option>
                  <option value="doctor">Doctor</option>
                </select>
              </div>

              <Field id="mobile" label="Phone Number" type="tel" value={mobile} onChange={setMobile} autoComplete="tel" />
              <Field id="city" label="City" value={city} onChange={setCity} autoComplete="address-level2" />
              <Field id="province" label="Province" value={province} onChange={setProvince} autoComplete="address-level1" />

              {role === "patient" && (
                <>
                  <Field id="address" label="Address" value={address} onChange={setAddress} autoComplete="street-address" />
                  <Field id="dob" label="Date of Birth" type="date" value={dob} onChange={setDob} autoComplete="bday" />
                  <div className="mb-2">
                    <label htmlFor="gender" className="block text-sm font-medium text-gray-700">Gender</label>
                    <select
                      id="gender"
                      className="mt-1 block w-full rounded-md border border-gray-300 p-2 text-gray-900"
                      value={gender}
                      onChange={(e) => setGender(e.target.value)}
                    >
                      {GENDERS.map((g) => <option key={g} value={g}>{g}</option>)}
                    </select>
                  </div>
                </>
              )}

              {role === "doctor" && (
                <>
                  <Field id="clinic" label="Clinic Location" value={clinic} onChange={setClinic} />
                  <Field id="country" label="Country" value={country} onChange={setCountry} autoComplete="country-name" />
                  <Field id="license" label="Medical Licence Number" value={license} onChange={setLicense} />
                  <div className="mb-2">
                    <label htmlFor="specialization" className="block text-sm font-medium text-gray-700">Specialization</label>
                    <select
                      id="specialization"
                      className="mt-1 block w-full rounded-md border border-gray-300 p-2 text-gray-900"
                      value={specialization}
                      onChange={(e) => setSpecialization(e.target.value)}
                    >
                      {SPECIALTIES.map((s) => <option key={s} value={s}>{s}</option>)}
                    </select>
                  </div>
                  <p className="mb-2 text-xs text-gray-500">
                    Doctor accounts must be verified by a clinic administrator before you can log in.
                  </p>
                </>
              )}
            </>
          )}

          <Button type="submit" disabled={busy} className="w-full mt-2">
            {busy ? "Please wait…" : isSignup ? "Sign Up" : "Login"}
          </Button>
        </form>

        <Button variant="ghost" type="button" className="w-full mt-2" onClick={() => { setIsSignup(!isSignup); setError(""); }}>
          {isSignup ? "Switch to Login" : "Switch to Sign Up"}
        </Button>

        {error && <p role="alert" className="text-red-600 mt-2 text-sm">{error}</p>}
      </CardContent>
    </Card>
  );
}
